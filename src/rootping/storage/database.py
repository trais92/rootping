"""Der einzige Zugriff auf die SQLite-Datenbank.

Kein anderes Modul öffnet die Datenbank oder schreibt SQL. Wer später etwas an
der Speicherung ändert (z. B. eine neue Spalte oder eine andere Datenbank),
ändert nur dieses Paket. Hintergrund: ADR-001, ``docs/datenmodell.md`` und
``docs/tech-stack.md`` Abschnitt 3.12.

Einstellungen der Verbindung und warum:

- ``journal_mode=WAL``: Der Messdienst schreibt, CLI und (später) MCP-Server
  lesen gleichzeitig, ohne sich zu blockieren.
- ``synchronous=NORMAL``: schnelle Commits; bei Stromausfall gehen höchstens
  die letzten Sekunden verloren, die Datei bleibt aber heil.
- ``foreign_keys=ON``: SQLite prüft Verweise sonst nicht.
- ``busy_timeout=5000``: kurze Sperren abwarten statt sofort einen Fehler melden.
  Das hilft nur, wenn eine Transaktion mit dem Schreiben beginnt, siehe
  :meth:`Storage._transaction`.
"""

import json
import logging
import re
import sqlite3
import time
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from enum import StrEnum
from importlib import resources
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from rootping.analysis.model import (
    Diagnosis,
    EndReason,
    Event,
    Incident,
    LabRun,
    Layer,
    Measurement,
    Source,
)
from rootping.platform.common import NetworkContext
from rootping.probes.base import ProbeResult
from rootping.timeutil import from_iso, to_iso

log = logging.getLogger(__name__)

SLOW_COMMIT_MS = 50.0
"""Ab dieser Dauer wird ein Commit als Warnung geloggt (Windows: Virenscanner, NTFS)."""

INCIDENT_SCHEMA_VERSION = 2
"""Ab dieser Schema-Version gibt es ``incidents`` und ``diagnoses`` (Migration 002)."""

LAB_SCHEMA_VERSION = 4
"""Ab dieser Schema-Version gibt es ``lab_runs`` und ``incidents.lab_run_id`` (Migration 004)."""

_MIGRATION_NAME = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")


class EventType(StrEnum):
    """Erlaubte Werte für ``events.type``."""

    GAP = "gap"
    """Messlücke, z. B. nach dem Ruhezustand."""
    NETWORK_CHANGE = "network_change"
    """Router, Netzwerkkarte oder VPN haben sich geändert (anderes WLAN, VPN an/aus)."""
    SERVICE_START = "service_start"
    """Der Messdienst wurde gestartet (für die Störungserkennung: Einschwingzeit)."""
    SERVICE_STOP = "service_stop"
    """Der Messdienst wurde ordentlich beendet (fehlt nach Absturz oder Stromausfall)."""


class MigrationError(RuntimeError):
    """Migrationen sind falsch nummeriert, oder die Datenbank ist neuer als RootPing."""


def load_migrations() -> list[tuple[int, str]]:
    """Liest alle Migrationen aus ``rootping/storage/migrations``.

    Returns:
        Liste von (Versionsnummer, SQL-Text), aufsteigend sortiert.

    Raises:
        MigrationError: Wenn ein Dateiname nicht dem Muster ``NNN_name.sql``
            folgt oder die Nummern Lücken haben.
    """
    folder = resources.files("rootping.storage.migrations")
    migrations: list[tuple[int, str]] = []
    for entry in folder.iterdir():
        if not entry.name.endswith(".sql"):
            continue
        match = _MIGRATION_NAME.match(entry.name)
        if match is None:
            raise MigrationError(f"Ungültiger Migrationsname: {entry.name}")
        migrations.append((int(match.group(1)), entry.read_text(encoding="utf-8")))
    migrations.sort()
    expected = list(range(1, len(migrations) + 1))
    if [number for number, _ in migrations] != expected:
        raise MigrationError("Migrationen müssen lückenlos ab 001 nummeriert sein.")
    return migrations


class Storage:
    """Verbindung zur RootPing-Datenbank mit allen Lese- und Schreibfunktionen.

    Verwendung::

        with Storage.open(path) as storage:
            storage.save_measurements(results, context_id)
    """

    def __init__(self, connection: sqlite3.Connection) -> None:
        """Übernimmt eine fertig eingerichtete Verbindung (normalerweise über :meth:`open`).

        Args:
            connection: Verbindung mit ``autocommit=False`` und ``row_factory=sqlite3.Row``.
        """
        self._conn = connection

    @classmethod
    def open(cls, path: Path, *, read_only: bool = False) -> Self:
        """Öffnet (und erzeugt bei Bedarf) die Datenbank und bringt das Schema auf Stand.

        Args:
            path: Pfad der SQLite-Datei. Fehlende Ordner werden angelegt.
            read_only: Nur lesend öffnen (für Werkzeuge, die nichts ändern dürfen).
                Dann wird nicht migriert; die Datei muss existieren.

        Returns:
            Die geöffnete Datenbank.

        Raises:
            MigrationError: Wenn die Datei von einer neueren RootPing-Version stammt.
        """
        if read_only:
            uri = f"{path.resolve().as_uri()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, autocommit=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(path, autocommit=True)
        try:
            conn.row_factory = sqlite3.Row
            # PRAGMAs vor jeder Transaktion setzen, sonst schlägt WAL fehl (Test T5).
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
            if not read_only:
                conn.execute("PRAGMA journal_mode = WAL")
                conn.execute("PRAGMA synchronous = NORMAL")
                _migrate(conn)
            # Ab hier gilt das Verhalten nach PEP 249: Änderungen erst mit commit() sichtbar.
            conn.autocommit = False
        except BaseException:
            conn.close()
            raise
        return cls(conn)

    def close(self) -> None:
        """Schließt die Verbindung. Nicht gespeicherte Änderungen werden verworfen."""
        self._conn.close()

    def __enter__(self) -> Self:
        """Erlaubt ``with Storage.open(...) as storage:``."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Schließt die Verbindung am Ende des ``with``-Blocks."""
        self.close()

    # --- Lesen ----------------------------------------------------------------

    def schema_version(self) -> int:
        """Gibt die Schema-Version zurück (``PRAGMA user_version``)."""
        return int(self._conn.execute("PRAGMA user_version").fetchone()[0])

    def recent_measurements(self, limit: int = 20) -> list[dict[str, Any]]:
        """Gibt die neuesten Messungen zurück, neueste zuerst.

        Args:
            limit: Höchstzahl der Zeilen.

        Returns:
            Eine Liste von Dictionaries mit den Spalten von ``measurements``.
        """
        rows = self._conn.execute(
            "SELECT * FROM measurements ORDER BY ts DESC, id DESC LIMIT ?", (limit,)
        )
        return [dict(row) for row in rows]

    def events(self) -> list[dict[str, Any]]:
        """Gibt alle Ereignisse in zeitlicher Reihenfolge zurück (``details`` als dict)."""
        rows = self._conn.execute("SELECT * FROM events ORDER BY ts, id")
        return [dict(row) | {"details": json.loads(row["details"])} for row in rows]

    def last_ids(self) -> tuple[int, int]:
        """Gibt die höchste ID in ``measurements`` und in ``events`` zurück (0, wenn leer).

        Die Störungserkennung merkt sich damit, bis wohin sie gelesen hat.
        """
        m = self._conn.execute("SELECT COALESCE(MAX(id), 0) FROM measurements").fetchone()[0]
        e = self._conn.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0]
        return int(m), int(e)

    def measurements_after(self, after_id: int, limit: int = 1000) -> list[Measurement]:
        """Gibt Messungen mit einer ID größer als ``after_id`` zurück, aufsteigend nach ID.

        Args:
            after_id: Zuletzt verarbeitete ID (0 = von Anfang an).
            limit: Höchstzahl der Zeilen pro Aufruf.

        Returns:
            Die Messungen in der Reihenfolge, in der sie gespeichert wurden.
        """
        rows = self._conn.execute(
            "SELECT * FROM measurements WHERE id > ? ORDER BY id LIMIT ?", (after_id, limit)
        )
        return [_to_measurement(row) for row in rows]

    def events_after(self, after_id: int) -> list[Event]:
        """Gibt Ereignisse mit einer ID größer als ``after_id`` zurück, aufsteigend nach ID.

        Args:
            after_id: Zuletzt verarbeitete ID (0 = von Anfang an).
        """
        rows = self._conn.execute("SELECT * FROM events WHERE id > ? ORDER BY id", (after_id,))
        return [_to_event(row) for row in rows]

    def measurements_between(self, start: datetime, end: datetime) -> list[Measurement]:
        """Gibt alle Messungen mit ``start <= ts <= end`` zurück, nach Zeit sortiert.

        Args:
            start: Beginn des Zeitfensters.
            end: Ende des Zeitfensters (einschließlich).
        """
        rows = self._conn.execute(
            "SELECT * FROM measurements WHERE ts >= ? AND ts <= ? ORDER BY ts, id",
            (to_iso(start), to_iso(end)),
        )
        return [_to_measurement(row) for row in rows]

    def first_id_since(self, since: datetime) -> int:
        """Gibt die ID der ersten Messung ab ``since`` minus 1 zurück (Startpunkt zum Nachspielen).

        Returns:
            Eine ID, nach der man mit :meth:`measurements_after` weiterliest;
            die höchste ID, wenn es keine Messung ab ``since`` gibt.
        """
        row = self._conn.execute(
            "SELECT MIN(id) FROM measurements WHERE ts >= ?", (to_iso(since),)
        ).fetchone()
        if row[0] is None:
            return self.last_ids()[0]
        return int(row[0]) - 1

    def event_id_before(self, since: datetime) -> int:
        """Gibt die höchste ID eines Ereignisses vor ``since`` zurück (0, wenn keins)."""
        row = self._conn.execute(
            "SELECT COALESCE(MAX(id), 0) FROM events WHERE ts < ?", (to_iso(since),)
        ).fetchone()
        return int(row[0])

    def latest_measurement_ts(self) -> datetime | None:
        """Gibt den Zeitpunkt der neuesten Messung zurück oder ``None`` ohne Messungen."""
        row = self._conn.execute("SELECT MAX(ts) FROM measurements").fetchone()
        return from_iso(row[0]) if row[0] else None

    def context(self, context_id: int | None) -> NetworkContext | None:
        """Gibt den Netzwerk-Kontext zu einer ID zurück (``None`` bei ``None`` oder unbekannt)."""
        if context_id is None:
            return None
        row = self._conn.execute(
            "SELECT gateway, interface, vpn, host, local_ip FROM network_contexts WHERE id = ?",
            (context_id,),
        ).fetchone()
        if row is None:
            return None
        return NetworkContext(
            row["gateway"], row["interface"], row["vpn"], host=row["host"], local_ip=row["local_ip"]
        )

    def lab_runs(self) -> list[LabRun]:
        """Gibt alle Laborläufe zurück, ältester zuerst (leer bei Schema-Version unter 4)."""
        if self.schema_version() < LAB_SCHEMA_VERSION:
            return []
        rows = self._conn.execute("SELECT * FROM lab_runs ORDER BY id")
        return [_to_lab_run(row) for row in rows]

    def has_incident_tables(self) -> bool:
        """Ob die Tabellen für Störungen und Diagnosen existieren (Schema-Version ab 2).

        Eine nur lesend geöffnete, ältere Datenbank wird nicht migriert und hat sie
        noch nicht.
        """
        return self.schema_version() >= INCIDENT_SCHEMA_VERSION

    def incidents(self, limit: int = 20) -> list[Incident]:
        """Gibt die neuesten Störungen zurück, neueste zuerst."""
        rows = self._conn.execute(
            "SELECT * FROM incidents ORDER BY start_ts DESC, id DESC LIMIT ?", (limit,)
        )
        return [_to_incident(row) for row in rows]

    def open_incidents(self) -> list[Incident]:
        """Gibt alle Störungen ohne Ende zurück, älteste zuerst."""
        rows = self._conn.execute("SELECT * FROM incidents WHERE end_ts IS NULL ORDER BY id")
        return [_to_incident(row) for row in rows]

    def incidents_without_diagnosis(self, source: Source) -> list[Incident]:
        """Gibt Störungen zurück, zu denen es noch keine Diagnose von ``source`` gibt."""
        rows = self._conn.execute(
            "SELECT * FROM incidents i WHERE NOT EXISTS "
            "(SELECT 1 FROM diagnoses d WHERE d.incident_id = i.id AND d.source = ?) ORDER BY id",
            (source.value,),
        )
        return [_to_incident(row) for row in rows]

    def diagnoses(self, incident_id: int) -> list[Diagnosis]:
        """Gibt alle Diagnosen einer Störung zurück, älteste zuerst."""
        rows = self._conn.execute(
            "SELECT * FROM diagnoses WHERE incident_id = ? ORDER BY id", (incident_id,)
        )
        return [_to_diagnosis(row) for row in rows]

    # --- Lesen für die Lese-Schicht (rootping.tools) ----------------------------

    def incident(self, incident_id: int) -> Incident | None:
        """Gibt eine Störung zurück oder ``None``, wenn es die ID nicht gibt."""
        row = self._conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
        return _to_incident(row) if row is not None else None

    def incidents_page(self, limit: int, offset: int = 0) -> list[Incident]:
        """Gibt eine Seite der Störungen zurück, neueste zuerst.

        Args:
            limit: Höchstzahl der Zeilen.
            offset: So viele der neuesten Störungen überspringen.
        """
        rows = self._conn.execute(
            "SELECT * FROM incidents ORDER BY start_ts DESC, id DESC LIMIT ? OFFSET ?",
            (limit, offset),
        )
        return [_to_incident(row) for row in rows]

    def incident_count(self) -> tuple[int, int]:
        """Gibt die Zahl aller Störungen und die Zahl der offenen zurück."""
        row = self._conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(end_ts IS NULL), 0) FROM incidents"
        ).fetchone()
        return int(row[0]), int(row[1])

    def diagnoses_for(self, incident_ids: Sequence[int]) -> dict[int, list[Diagnosis]]:
        """Gibt die Diagnosen mehrerer Störungen zurück, je Störung älteste zuerst.

        Args:
            incident_ids: Die Störungen. Störungen ohne Diagnose fehlen im Ergebnis.
        """
        result: dict[int, list[Diagnosis]] = {}
        if not incident_ids:
            return result
        # Die IDs gehen als ein JSON-Parameter mit; so bleibt der SQL-Text fest.
        rows = self._conn.execute(
            "SELECT * FROM diagnoses WHERE incident_id IN (SELECT value FROM json_each(?)) "
            "ORDER BY id",
            (json.dumps(list(incident_ids)),),
        )
        for row in rows:
            result.setdefault(int(row["incident_id"]), []).append(_to_diagnosis(row))
        return result

    def agent_cost_since(self, since: datetime) -> float:
        """Summe der Kosten aller Agent-Diagnosen seit ``since`` in US-Dollar (Tagesbudget)."""
        row = self._conn.execute(
            "SELECT COALESCE(SUM(cost_usd), 0) FROM diagnoses WHERE source = ? AND created_ts >= ?",
            (Source.AGENT.value, to_iso(since)),
        ).fetchone()
        return float(row[0])

    def diagnosis_counts(self) -> list[tuple[str, str, int]]:
        """Zählt Diagnosen nach Quelle und Schicht, z. B. ``("rules", "dns", 3)``."""
        rows = self._conn.execute(
            "SELECT source, layer, COUNT(*) FROM diagnoses GROUP BY source, layer "
            "ORDER BY source, layer"
        )
        return [(str(r[0]), str(r[1]), int(r[2])) for r in rows]

    def events_between(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        """Gibt die Ereignisse mit ``start <= ts <= end`` zurück (``details`` als dict).

        Args:
            start: Beginn des Zeitfensters.
            end: Ende des Zeitfensters (einschließlich).
        """
        rows = self._conn.execute(
            "SELECT * FROM events WHERE ts >= ? AND ts <= ? ORDER BY ts, id",
            (to_iso(start), to_iso(end)),
        )
        return [dict(row) | {"details": json.loads(row["details"])} for row in rows]

    def measurement_buckets(
        self, start: datetime, end: datetime, bucket_seconds: int
    ) -> list[dict[str, Any]]:
        """Fasst Messungen pro Messreihe in gleich langen Zeitabschnitten zusammen.

        Für Verlaufsdiagramme über lange Zeiträume: Statt 8640 Runden pro Tag
        und Messreihe kommen höchstens so viele Zeilen zurück, wie Abschnitte
        in das Zeitfenster passen. Die Rechnung macht SQLite.

        Args:
            start: Beginn des Zeitfensters.
            end: Ende des Zeitfensters (einschließlich).
            bucket_seconds: Länge eines Abschnitts in Sekunden (mindestens 1).

        Returns:
            Eine Zeile pro Messreihe und Abschnitt, sortiert nach Probe, Ziel und
            Zeit, mit den Schlüsseln ``probe``, ``target``, ``bucket`` (Beginn
            des Abschnitts in Unix-Sekunden), ``rounds``, ``failed`` (Runden mit
            ``ok = 0``), ``latency_avg``, ``latency_max``, ``max_ms``,
            ``loss_avg``, ``loss_max`` und ``jitter_avg``.
        """
        size = max(1, int(bucket_seconds))
        rows = self._conn.execute(
            "SELECT probe, target, "
            "CAST(strftime('%s', ts) AS INTEGER) / ? * ? AS bucket, "
            "COUNT(*) AS rounds, SUM(ok = 0) AS failed, "
            "AVG(latency_ms) AS latency_avg, MAX(latency_ms) AS latency_max, "
            "MAX(max_ms) AS max_ms, AVG(loss_pct) AS loss_avg, MAX(loss_pct) AS loss_max, "
            "AVG(jitter_ms) AS jitter_avg "
            "FROM measurements WHERE ts >= ? AND ts <= ? "
            "GROUP BY probe, target, bucket ORDER BY probe, target, bucket",
            (size, size, to_iso(start), to_iso(end)),
        )
        return [dict(row) for row in rows]

    def network_contexts(self) -> list[dict[str, Any]]:
        """Gibt alle Netzwerk-Kontexte mit Nutzung zurück, zuletzt genutzte zuerst.

        Returns:
            Je Kontext die Spalten von ``network_contexts`` plus ``measurements``
            (Anzahl Messungen), ``first_ts`` und ``last_ts`` (erste und letzte
            Messung, ``None`` ohne Messungen).
        """
        rows = self._conn.execute(
            "SELECT c.*, COUNT(m.id) AS measurements, MIN(m.ts) AS first_ts, MAX(m.ts) AS last_ts "
            "FROM network_contexts c LEFT JOIN measurements m ON m.context_id = c.id "
            "GROUP BY c.id ORDER BY last_ts IS NULL, last_ts DESC, c.id DESC"
        )
        return [dict(row) for row in rows]

    def measurement_count(self) -> int:
        """Gibt die Zahl aller gespeicherten Messungen zurück."""
        return int(self._conn.execute("SELECT COUNT(*) FROM measurements").fetchone()[0])

    def earliest_measurement_ts(self) -> datetime | None:
        """Gibt den Zeitpunkt der ältesten Messung zurück oder ``None`` ohne Messungen."""
        row = self._conn.execute("SELECT MIN(ts) FROM measurements").fetchone()
        return from_iso(row[0]) if row[0] else None

    # --- Schreiben --------------------------------------------------------------

    def context_id_for(self, context: NetworkContext, seen_at: datetime) -> int:
        """Gibt die ID des Netzwerk-Kontexts zurück und legt ihn bei Bedarf an.

        Args:
            context: Router, Netzwerkkarte, VPN, Rechnername und eigene IP.
            seen_at: Zeitpunkt, an dem der Kontext beobachtet wurde (für ``first_seen``).

        Returns:
            Die ID in ``network_contexts``.
        """
        key = (context.gateway, context.interface, context.vpn, context.host, context.local_ip)
        with self._transaction():
            self._conn.execute(
                "INSERT INTO network_contexts "
                "(gateway, interface, vpn, host, local_ip, first_seen) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (gateway, interface, vpn, host, local_ip) DO NOTHING",
                (*key, to_iso(seen_at)),
            )
            row = self._conn.execute(
                "SELECT id FROM network_contexts WHERE gateway = ? AND interface = ? AND vpn = ? "
                "AND host = ? AND local_ip = ?",
                key,
            ).fetchone()
        return int(row["id"])

    def save_measurements(self, results: Sequence[ProbeResult], context_id: int | None) -> None:
        """Speichert die Ergebnisse einer Messrunde in einer Transaktion.

        Args:
            results: Ergebnisse, eine Zeile pro Ergebnis.
            context_id: Netzwerk-Kontext der Runde oder ``None``, wenn kein Netz erkannt wurde.
        """
        with self._transaction():
            self._conn.executemany(
                "INSERT INTO measurements (ts, probe, target, ok, latency_ms, loss_pct, jitter_ms, "
                "max_ms, error, context_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                _measurement_rows(results, context_id),
            )

    def add_event(
        self,
        event_type: EventType,
        ts: datetime,
        context_id: int | None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Speichert ein Ereignis (Messlücke oder Netzwechsel).

        Args:
            event_type: Art des Ereignisses.
            ts: Zeitpunkt.
            context_id: Betroffener Netzwerk-Kontext, falls bekannt.
            details: Zusätzliche Angaben, werden als JSON gespeichert.
        """
        with self._transaction():
            self._conn.execute(
                "INSERT INTO events (ts, type, context_id, details) VALUES (?, ?, ?, ?)",
                (to_iso(ts), event_type.value, context_id, json.dumps(details or {})),
            )

    def open_incident(
        self, start_ts: datetime, trigger: dict[str, Any], context_id: int | None
    ) -> int:
        """Speichert eine neue, offene Störung.

        Args:
            start_ts: Beginn der Störung.
            trigger: Was die Erkennung ausgelöst hat (wird als JSON gespeichert).
            context_id: Netzwerk-Kontext oder ``None``.

        Returns:
            Die ID der Störung.
        """
        with self._transaction():
            cursor = self._conn.execute(
                "INSERT INTO incidents (start_ts, trigger, context_id) VALUES (?, ?, ?)",
                (to_iso(start_ts), json.dumps(trigger), context_id),
            )
        return int(cursor.lastrowid or 0)

    def close_incident(self, incident_id: int, end_ts: datetime, reason: EndReason) -> None:
        """Beendet eine Störung.

        Args:
            incident_id: Die Störung.
            end_ts: Ende der Störung.
            reason: Warum sie endet.
        """
        with self._transaction():
            self._conn.execute(
                "UPDATE incidents SET end_ts = ?, end_reason = ? WHERE id = ? AND end_ts IS NULL",
                (to_iso(end_ts), reason.value, incident_id),
            )

    def add_diagnosis(self, diagnosis: Diagnosis) -> int:
        """Speichert eine Diagnose (von den Regeln oder vom Agenten).

        Args:
            diagnosis: Die Diagnose; ``diagnosis.id`` wird ignoriert.

        Returns:
            Die ID der Diagnose.
        """
        d = diagnosis
        with self._transaction():
            cursor = self._conn.execute(
                "INSERT INTO diagnoses (incident_id, source, layer, other_layers, cause, "
                "confidence, evidence, recommendation, model, tokens_in, tokens_out, cost_usd, "
                "duration_ms, created_ts, details) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    d.incident_id,
                    d.source.value,
                    d.layer.value,
                    json.dumps([layer.value for layer in d.other_layers]),
                    d.cause,
                    d.confidence,
                    json.dumps(d.evidence, ensure_ascii=False),
                    d.recommendation,
                    d.model,
                    d.tokens_in,
                    d.tokens_out,
                    d.cost_usd,
                    d.duration_ms,
                    to_iso(d.created_ts),
                    json.dumps(d.details, ensure_ascii=False),
                ),
            )
        return int(cursor.lastrowid or 0)

    def add_lab_run(self, run: LabRun) -> int:
        """Speichert einen Laborlauf und ordnet ihm alle noch freien Störungen zu.

        Im Labor schreibt jeder Lauf in eine eigene Datenbank. Alle Störungen darin
        ohne Laborlauf gehören deshalb zu diesem Lauf (``docs/labor.md``).

        Args:
            run: Der Laborlauf; ``run.id`` wird ignoriert.

        Returns:
            Die ID des Laborlaufs.
        """
        with self._transaction():
            cursor = self._conn.execute(
                "INSERT INTO lab_runs (scenario, expected_layer, expected_other, start_ts, "
                "end_ts, params) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    run.scenario,
                    run.expected_layer.value,
                    json.dumps([layer.value for layer in run.expected_other]),
                    to_iso(run.start_ts),
                    to_iso(run.end_ts),
                    json.dumps(run.params, ensure_ascii=False),
                ),
            )
            run_id = int(cursor.lastrowid or 0)
            self._conn.execute(
                "UPDATE incidents SET lab_run_id = ? WHERE lab_run_id IS NULL", (run_id,)
            )
        return run_id

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        """Alles im Block gilt ganz oder gar nicht: Commit am Ende, Rollback bei Fehler.

        Jede Transaktion beginnt mit einem frischen Stand der Datenbank. Mit
        ``autocommit=False`` hält sonst schon ein früheres ``SELECT`` den alten
        Stand fest. Hat inzwischen eine andere Verbindung geschrieben (Messdienst
        während einer KI-Diagnose oder umgekehrt), meldet SQLite beim Schreiben
        sofort „database is locked“, ohne ``busy_timeout`` abzuwarten. Aus
        demselben Grund muss die erste Anweisung im Block eine schreibende sein.

        Dauert der Commit länger als :data:`SLOW_COMMIT_MS`, wird gewarnt.
        """
        self._conn.rollback()  # beendet nur den Lesestand; Ungespeichertes gibt es hier nie
        try:
            yield
        except BaseException:
            self._conn.rollback()
            raise
        start = time.perf_counter()
        self._conn.commit()
        duration_ms = (time.perf_counter() - start) * 1000
        if duration_ms > SLOW_COMMIT_MS:
            log.warning("Langsamer Commit: %.0f ms", duration_ms)


def _measurement_rows(
    results: Iterable[ProbeResult], context_id: int | None
) -> Iterable[tuple[Any, ...]]:
    """Wandelt Ergebnisse in Zeilen für ``INSERT INTO measurements`` um."""
    for r in results:
        yield (
            to_iso(r.ts),
            r.probe,
            r.target,
            int(r.ok),
            r.latency_ms,
            r.loss_pct,
            r.jitter_ms,
            r.max_ms,
            r.error,
            context_id,
        )


def _to_measurement(row: sqlite3.Row) -> Measurement:
    """Wandelt eine Zeile aus ``measurements`` in eine :class:`Measurement` um."""
    return Measurement(
        id=row["id"],
        ts=from_iso(row["ts"]),
        probe=row["probe"],
        target=row["target"],
        ok=bool(row["ok"]),
        latency_ms=row["latency_ms"],
        loss_pct=row["loss_pct"],
        jitter_ms=row["jitter_ms"],
        max_ms=row["max_ms"],
        error=row["error"],
        context_id=row["context_id"],
    )


def _to_event(row: sqlite3.Row) -> Event:
    """Wandelt eine Zeile aus ``events`` in ein :class:`Event` um."""
    return Event(
        id=row["id"], ts=from_iso(row["ts"]), type=row["type"], context_id=row["context_id"]
    )


def _to_incident(row: sqlite3.Row) -> Incident:
    """Wandelt eine Zeile aus ``incidents`` in ein :class:`Incident` um."""
    return Incident(
        id=row["id"],
        start_ts=from_iso(row["start_ts"]),
        trigger=json.loads(row["trigger"]),
        context_id=row["context_id"],
        end_ts=from_iso(row["end_ts"]) if row["end_ts"] else None,
        end_reason=EndReason(row["end_reason"]) if row["end_reason"] else None,
    )


def _to_diagnosis(row: sqlite3.Row) -> Diagnosis:
    """Wandelt eine Zeile aus ``diagnoses`` in eine :class:`Diagnosis` um."""
    return Diagnosis(
        id=row["id"],
        incident_id=row["incident_id"],
        source=Source(row["source"]),
        layer=Layer(row["layer"]),
        other_layers=[Layer(value) for value in json.loads(row["other_layers"])],
        cause=row["cause"],
        confidence=row["confidence"],
        evidence=json.loads(row["evidence"]),
        recommendation=row["recommendation"],
        model=row["model"],
        tokens_in=row["tokens_in"],
        tokens_out=row["tokens_out"],
        cost_usd=row["cost_usd"],
        duration_ms=row["duration_ms"],
        created_ts=from_iso(row["created_ts"]),
        # Nur lesend geöffnete Datenbanken vor Migration 005 haben die Spalte noch nicht.
        # sqlite3.Row prüft mit "in" die Werte, nicht die Spaltennamen, daher keys().
        details=json.loads(row["details"]) if "details" in row.keys() else {},  # noqa: SIM118
    )


def _to_lab_run(row: sqlite3.Row) -> LabRun:
    """Wandelt eine Zeile aus ``lab_runs`` in einen :class:`LabRun` um."""
    return LabRun(
        id=row["id"],
        scenario=row["scenario"],
        expected_layer=Layer(row["expected_layer"]),
        expected_other=[Layer(v) for v in json.loads(row["expected_other"])],
        start_ts=from_iso(row["start_ts"]),
        end_ts=from_iso(row["end_ts"]),
        params=json.loads(row["params"]),
    )


def _migrate(conn: sqlite3.Connection) -> None:
    """Spielt alle fehlenden Migrationen der Reihe nach ein, jede in eigener Transaktion.

    Args:
        conn: Verbindung im Autocommit-Modus.

    Raises:
        MigrationError: Wenn die Datenbank neuer ist als die bekannten Migrationen.
    """
    current = int(conn.execute("PRAGMA user_version").fetchone()[0])
    migrations = load_migrations()
    if current > len(migrations):
        raise MigrationError(
            f"Die Datenbank hat Schema-Version {current}, diese RootPing-Version kennt nur "
            f"{len(migrations)}. Bitte RootPing aktualisieren."
        )
    for number, sql in migrations[current:]:
        log.info("Datenbank-Migration %03d wird eingespielt", number)
        # Fremdschlüssel-Prüfung aus, damit eine Migration eine Tabelle neu aufbauen
        # darf (SQLite-Doku „Making Other Kinds Of Table Schema Changes“). Geht nur
        # außerhalb einer Transaktion. Vor dem COMMIT werden alle Verweise geprüft.
        conn.execute("PRAGMA foreign_keys = OFF")
        try:
            # Alles in einer Transaktion: Entweder die ganze Migration gilt oder nichts.
            conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {number};")
            broken = conn.execute("PRAGMA foreign_key_check").fetchall()
            if broken:
                raise MigrationError(
                    f"Migration {number:03d} hinterlässt {len(broken)} ungültige Verweise."
                )
            conn.execute("COMMIT")
        except sqlite3.Error, MigrationError:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.execute("PRAGMA foreign_keys = ON")
