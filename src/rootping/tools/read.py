"""Lesende Werkzeuge über die Datenbank (ADR-014).

Jede Funktion hier ist ein Werkzeug: Sie bekommt eine **nur lesend** geöffnete
Datenbank (``Storage.open(path, read_only=True)``) und geprüfte Eingaben und
gibt ein festes Modell aus :mod:`rootping.tools.models` zurück. Sie schreibt
nie etwas und kennt kein HTTP, keine Konsole und keine KI. Deshalb können
Weboberfläche, später der Claude-Agent und der MCP-Server dieselben Funktionen
benutzen.

Bewertungen („auffällig“) werden mit den **aktuellen** Schwellen berechnet,
nicht gespeichert (wie bei ``rootping status``, ``docs/erkennung.md``).

Kein Werkzeug gibt Daten des Störungslabors heraus (Szenario-Namen, erwartete
Ursachen), damit ein Agent die Lösung nicht nachschlagen kann.

Ungültige Eingaben lösen ``ValueError`` mit einer Meldung für Menschen aus.
"""

import math
from collections import Counter
from collections.abc import Sequence
from datetime import datetime, timedelta

from rootping.analysis.anomaly import ThresholdsSettings, assess, describe
from rootping.analysis.engine import StreamStats, count_round
from rootping.analysis.model import (
    Assessment,
    Diagnosis,
    Incident,
    Layer,
    Measurement,
    Source,
    Violation,
)
from rootping.storage import Storage
from rootping.timeutil import from_iso
from rootping.tools.models import (
    Comparison,
    DiagnosisOut,
    EventOut,
    Heatmap,
    IncidentComparison,
    IncidentDetail,
    IncidentList,
    IncidentOut,
    MeasurementOut,
    MeasurementPage,
    NetworkContextOut,
    Overview,
    Series,
    SeriesResult,
    StatisticsResult,
    StreamState,
    StreamStatistics,
    ViolationOut,
)

MAX_LIMIT = 1000
"""Höchstzahl Zeilen pro Seite (schützt vor versehentlich riesigen Antworten)."""

MAX_POINTS = 5000
"""Höchstzahl Abschnitte pro Messreihe in :func:`get_series`."""

MIN_BUCKET_SECONDS = 10
"""Kleinster Abschnitt im Verlauf: so lang wie eine Ping-Runde."""

MAX_SPAN = timedelta(days=366)
"""Längstes Zeitfenster, das ein Werkzeug annimmt."""

MAX_STATS_DAYS = 31
"""Kennzahlen und Heatmap rechnen über einzelne Runden; längere Fenster werden gekürzt."""


# --- Eingaben prüfen ------------------------------------------------------------


def _check_window(start: datetime, end: datetime) -> None:
    """Prüft ein Zeitfenster: beide mit Zeitzone, Beginn vor Ende, nicht zu lang."""
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("Zeitpunkte brauchen eine Zeitzone.")
    if start >= end:
        raise ValueError("Der Beginn muss vor dem Ende liegen.")
    if end - start > MAX_SPAN:
        raise ValueError(f"Das Zeitfenster darf höchstens {MAX_SPAN.days} Tage lang sein.")


def _check_page(limit: int, offset: int) -> None:
    """Prüft Seitengröße und Versatz."""
    if not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit muss zwischen 1 und {MAX_LIMIT} liegen.")
    if offset < 0:
        raise ValueError("offset darf nicht negativ sein.")


# --- Umwandeln in Ausgabemodelle -------------------------------------------------


def violation_out(v: Violation) -> ViolationOut:
    """Wandelt eine Schwellen-Verletzung in das Ausgabemodell um (auch für ``tools.live``)."""
    return ViolationOut(metric=v.metric, value=v.value, threshold=v.threshold, text=describe(v))


def _measurement(m: Measurement, thresholds: ThresholdsSettings) -> MeasurementOut:
    """Wandelt eine Messrunde um und bewertet sie mit den aktuellen Schwellen."""
    state, found = assess(m, thresholds)
    return MeasurementOut(
        id=m.id,
        ts=m.ts,
        probe=m.probe,
        target=m.target,
        ok=m.ok,
        latency_ms=m.latency_ms,
        loss_pct=m.loss_pct,
        jitter_ms=m.jitter_ms,
        max_ms=m.max_ms,
        error=m.error,
        context_id=m.context_id,
        assessment=state.value,
        violations=[violation_out(v) for v in found],
    )


def _diagnosis(d: Diagnosis) -> DiagnosisOut:
    """Wandelt eine Diagnose in das Ausgabemodell um."""
    return DiagnosisOut(
        id=d.id or 0,
        incident_id=d.incident_id,
        source=d.source.value,
        layer=d.layer.value,
        other_layers=[layer.value for layer in d.other_layers],
        cause=d.cause,
        confidence=d.confidence,
        evidence=d.evidence,
        recommendation=d.recommendation,
        model=d.model,
        tokens_in=d.tokens_in,
        tokens_out=d.tokens_out,
        cost_usd=d.cost_usd,
        duration_ms=d.duration_ms,
        created_ts=d.created_ts,
        details=d.details,
    )


def _incident(inc: Incident, now: datetime, diagnoses: Sequence[Diagnosis]) -> IncidentOut:
    """Wandelt eine Störung samt Diagnosen um; offene Störungen dauern bis ``now``."""
    end = inc.end_ts or now
    return IncidentOut(
        id=inc.id,
        start_ts=inc.start_ts,
        end_ts=inc.end_ts,
        end_reason=inc.end_reason.value if inc.end_reason else None,
        is_open=inc.end_ts is None,
        duration_s=max(0.0, (end - inc.start_ts).total_seconds()),
        trigger=inc.trigger,
        context_id=inc.context_id,
        diagnoses=[_diagnosis(d) for d in diagnoses],
    )


def _context_row(row: dict[str, object]) -> NetworkContextOut:
    """Wandelt eine Zeile aus ``Storage.network_contexts`` um."""

    def ts(key: str) -> datetime | None:
        value = row.get(key)
        return from_iso(str(value)) if value else None

    first_seen = ts("first_seen")
    assert first_seen is not None  # Spalte ist NOT NULL
    measurements = row.get("measurements")
    return NetworkContextOut(
        id=int(str(row["id"])),
        host=str(row["host"]),
        local_ip=str(row["local_ip"]),
        gateway=str(row["gateway"]),
        interface=str(row["interface"]),
        vpn=str(row["vpn"]),
        first_seen=first_seen,
        measurements=int(str(measurements)) if measurements is not None else None,
        first_ts=ts("first_ts"),
        last_ts=ts("last_ts"),
    )


def _events(storage: Storage, start: datetime, end: datetime) -> list[EventOut]:
    """Liest die Ereignisse eines Zeitfensters als Ausgabemodelle."""
    return [
        EventOut(
            id=int(e["id"]),
            ts=from_iso(e["ts"]),
            type=str(e["type"]),
            context_id=e["context_id"],
            details=e["details"],
        )
        for e in storage.events_between(start, end)
    ]


# --- Werkzeuge -------------------------------------------------------------------


def list_network_contexts(storage: Storage) -> list[NetworkContextOut]:
    """Listet alle Geräte und Netze, in denen gemessen wurde, zuletzt genutzte zuerst.

    Args:
        storage: Nur lesend geöffnete Datenbank.

    Returns:
        Je Kontext Gerät, eigene IP, Router, Karte, VPN und wie viel dort gemessen wurde.
    """
    return [_context_row(row) for row in storage.network_contexts()]


def get_network_context(storage: Storage, context_id: int) -> NetworkContextOut | None:
    """Gibt Gerät und Netz zu einer Kontext-ID zurück.

    Args:
        storage: Nur lesend geöffnete Datenbank.
        context_id: Wert aus ``context_id`` einer Messung, Störung oder eines Ereignisses.

    Returns:
        Den Kontext oder ``None``, wenn es die ID nicht gibt.
    """
    for row in storage.network_contexts():
        if row["id"] == context_id:
            return _context_row(row)
    return None


def get_events(storage: Storage, start: datetime, end: datetime) -> list[EventOut]:
    """Gibt Messlücken, Netzwechsel und Start/Stopp des Messdiensts in einem Zeitfenster zurück.

    Args:
        storage: Nur lesend geöffnete Datenbank.
        start: Beginn (mit Zeitzone).
        end: Ende (mit Zeitzone, einschließlich).

    Raises:
        ValueError: Bei ungültigem Zeitfenster.
    """
    _check_window(start, end)
    return _events(storage, start, end)


def get_measurements(
    storage: Storage,
    thresholds: ThresholdsSettings,
    start: datetime,
    end: datetime,
    *,
    probe: str | None = None,
    target: str | None = None,
    only_anomalous: bool = False,
    limit: int = 200,
    offset: int = 0,
) -> MeasurementPage:
    """Gibt einzelne Messrunden eines Zeitfensters zurück, neueste zuerst, mit Bewertung.

    Args:
        storage: Nur lesend geöffnete Datenbank.
        thresholds: Aktuelle Schwellen (für ``assessment`` und ``violations``).
        start: Beginn (mit Zeitzone).
        end: Ende (mit Zeitzone, einschließlich).
        probe: Nur diese Messart, z. B. ``ping_gateway``.
        target: Nur dieses Ziel, z. B. ``1.1.1.1``.
        only_anomalous: Nur auffällige Runden.
        limit: Höchstzahl pro Seite (1 bis :data:`MAX_LIMIT`).
        offset: So viele passende Runden überspringen (zum Blättern).

    Returns:
        Eine Seite mit der Gesamtzahl passender Runden.

    Raises:
        ValueError: Bei ungültigem Zeitfenster oder ungültiger Seite.
    """
    _check_window(start, end)
    _check_page(limit, offset)
    matches: list[MeasurementOut] = []
    for m in reversed(storage.measurements_between(start, end)):
        if (probe and m.probe != probe) or (target and m.target != target):
            continue
        out = _measurement(m, thresholds)
        if only_anomalous and out.assessment != Assessment.ANOMALOUS.value:
            continue
        matches.append(out)
    return MeasurementPage(
        start=start,
        end=end,
        total=len(matches),
        limit=limit,
        offset=offset,
        items=matches[offset : offset + limit],
    )


def get_series(
    storage: Storage,
    thresholds: ThresholdsSettings,
    start: datetime,
    end: datetime,
    *,
    max_points: int = 600,
) -> SeriesResult:
    """Gibt den verdichteten Verlauf aller Messreihen für Diagramme zurück.

    Das Zeitfenster wird in höchstens ``max_points`` gleich lange Abschnitte
    geteilt (mindestens :data:`MIN_BUCKET_SECONDS` lang). Pro Abschnitt gibt es
    Mittel- und Höchstwerte. Kurze Zeitfenster zeigen so jede Runde einzeln,
    lange bleiben trotzdem schnell.

    Args:
        storage: Nur lesend geöffnete Datenbank.
        thresholds: Aktuelle Schwellen (werden zum Einzeichnen mitgeliefert).
        start: Beginn (mit Zeitzone).
        end: Ende (mit Zeitzone).
        max_points: Höchstzahl Abschnitte pro Messreihe (10 bis :data:`MAX_POINTS`).

    Returns:
        Verlauf je Messreihe, Störungen und Ereignisse im Zeitfenster, Schwellen.

    Raises:
        ValueError: Bei ungültigem Zeitfenster oder ``max_points``.
    """
    _check_window(start, end)
    if not 10 <= max_points <= MAX_POINTS:
        raise ValueError(f"max_points muss zwischen 10 und {MAX_POINTS} liegen.")
    span = (end - start).total_seconds()
    bucket = max(MIN_BUCKET_SECONDS, math.ceil(span / max_points))

    grouped: dict[tuple[str, str], list[dict[str, object]]] = {}
    for row in storage.measurement_buckets(start, end, bucket):
        grouped.setdefault((str(row["probe"]), str(row["target"])), []).append(row)

    def col(rows: list[dict[str, object]], key: str) -> list[float | None]:
        return [None if r[key] is None else float(str(r[key])) for r in rows]

    series = [
        Series(
            probe=probe,
            target=target,
            t=[int(str(r["bucket"])) for r in rows],
            rounds=[int(str(r["rounds"])) for r in rows],
            failed=[int(str(r["failed"] or 0)) for r in rows],
            latency_avg=col(rows, "latency_avg"),
            latency_max=col(rows, "latency_max"),
            max_ms=col(rows, "max_ms"),
            loss_avg=col(rows, "loss_avg"),
            loss_max=col(rows, "loss_max"),
            jitter_avg=col(rows, "jitter_avg"),
        )
        for (probe, target), rows in sorted(grouped.items())
    ]

    incidents: list[IncidentOut] = []
    if storage.has_incident_tables():
        # Störungen, die das Fenster berühren: begonnen vor dem Ende, nicht vor dem Beginn beendet.
        for inc in storage.incidents_page(limit=MAX_LIMIT):
            if inc.start_ts <= end and (inc.end_ts is None or inc.end_ts >= start):
                incidents.append(_incident(inc, end, []))

    limits = {
        name: getattr(thresholds, name).model_dump()
        for name in type(thresholds).model_fields
        if name != "ignore_errors"
    }
    return SeriesResult(
        start=start,
        end=end,
        bucket_seconds=bucket,
        series=series,
        incidents=sorted(incidents, key=lambda i: i.start_ts),
        events=_events(storage, start, end),
        thresholds=limits,
    )


def list_incidents(
    storage: Storage, now: datetime, *, limit: int = 50, offset: int = 0
) -> IncidentList:
    """Listet Störungen mit allen Diagnosen, neueste zuerst.

    Args:
        storage: Nur lesend geöffnete Datenbank.
        now: Jetzt (für die Dauer offener Störungen).
        limit: Höchstzahl pro Seite (1 bis :data:`MAX_LIMIT`).
        offset: So viele der neuesten Störungen überspringen.

    Raises:
        ValueError: Bei ungültiger Seite.
    """
    _check_page(limit, offset)
    if not storage.has_incident_tables():
        return IncidentList(total=0, open=0, limit=limit, offset=offset, items=[])
    total, open_count = storage.incident_count()
    page = storage.incidents_page(limit, offset)
    diagnoses = storage.diagnoses_for([inc.id for inc in page])
    items = [_incident(inc, now, diagnoses.get(inc.id, [])) for inc in page]
    return IncidentList(total=total, open=open_count, limit=limit, offset=offset, items=items)


def get_incident(
    storage: Storage,
    incident_id: int,
    now: datetime,
    *,
    window_before_s: float = 30,
    window_after_s: float = 60,
) -> IncidentDetail | None:
    """Gibt eine Störung mit Diagnosen, Gerät/Netz und Ereignissen zurück.

    Das Zeitfenster entspricht dem der Regel-Diagnose (``[rules]`` in der
    Konfiguration): von ``window_before_s`` vor dem Beginn bis
    ``window_after_s`` nach dem Ende (offene Störungen: bis ``now``).

    Args:
        storage: Nur lesend geöffnete Datenbank.
        incident_id: Die Störung.
        now: Jetzt.
        window_before_s: Sekunden vor dem Beginn.
        window_after_s: Sekunden nach dem Ende.

    Returns:
        Die Störung oder ``None``, wenn es sie nicht gibt.
    """
    if not storage.has_incident_tables():
        return None
    inc = storage.incident(incident_id)
    if inc is None:
        return None
    window_start = inc.start_ts - timedelta(seconds=window_before_s)
    window_end = min(now, (inc.end_ts or now) + timedelta(seconds=window_after_s))
    window_end = max(window_end, inc.start_ts + timedelta(seconds=1))
    context = get_network_context(storage, inc.context_id) if inc.context_id else None
    return IncidentDetail(
        incident=_incident(inc, now, storage.diagnoses(inc.id)),
        context=context,
        window_start=window_start,
        window_end=window_end,
        events=_events(storage, window_start, window_end),
    )


def get_diagnoses(
    storage: Storage, incident_id: int, source: str | None = None
) -> list[DiagnosisOut]:
    """Gibt die Diagnosen einer Störung zurück, älteste zuerst.

    Args:
        storage: Nur lesend geöffnete Datenbank.
        incident_id: Die Störung.
        source: Nur diese Quelle (``rules`` oder ``agent``), sonst alle.

    Raises:
        ValueError: Bei unbekannter Quelle.
    """
    if source is not None and source not in {s.value for s in Source}:
        raise ValueError(f"Unbekannte Quelle '{source}'.")
    if not storage.has_incident_tables():
        return []
    found = [_diagnosis(d) for d in storage.diagnoses(incident_id)]
    return [d for d in found if source is None or d.source == source]


def get_rule_diagnosis(storage: Storage, incident_id: int) -> DiagnosisOut | None:
    """Gibt die neueste Regel-Diagnose einer Störung zurück (``None``, wenn es keine gibt)."""
    found = get_diagnoses(storage, incident_id, Source.RULES.value)
    return found[-1] if found else None


def compare_diagnoses(storage: Storage, *, recent: int = 50) -> Comparison:
    """Vergleicht die Quellen der Diagnosen: Regeln gegen KI-Agent.

    Solange es nur Regel-Diagnosen gibt, sind ``compared`` und ``agreed`` 0.
    Sobald der Agent in dieselbe Tabelle schreibt (``source = 'agent'``),
    erscheint er hier ohne Änderung am Code.

    Args:
        storage: Nur lesend geöffnete Datenbank.
        recent: So viele der neuesten Störungen einzeln aufführen (1 bis :data:`MAX_LIMIT`).

    Raises:
        ValueError: Bei ungültigem ``recent``.
    """
    _check_page(recent, 0)
    sources = [s.value for s in Source]
    layers = [layer.value for layer in Layer]
    counts: dict[str, dict[str, int]] = {s: dict.fromkeys(layers, 0) for s in sources}
    if not storage.has_incident_tables():
        return Comparison(
            sources=sources, layers=layers, counts=counts, incidents_total=0,
            diagnosed=dict.fromkeys(sources, 0), compared=0, agreed=0, incidents=[],
        )  # fmt: skip
    for source, layer, n in storage.diagnosis_counts():
        counts.setdefault(source, dict.fromkeys(layers, 0))[layer] = n

    total, _ = storage.incident_count()
    all_incidents = storage.incidents_page(limit=max(total, 1))
    by_incident = storage.diagnoses_for([inc.id for inc in all_incidents])
    diagnosed: Counter[str] = Counter()
    compared = agreed = 0
    rows: list[IncidentComparison] = []
    for inc in all_incidents:
        latest: dict[str, str] = {}
        for d in by_incident.get(inc.id, []):
            latest[d.source.value] = d.layer.value  # älteste zuerst: die neueste gewinnt
        diagnosed.update(latest.keys())
        agree: bool | None = None
        if len(latest) >= 2:
            compared += 1
            agree = len(set(latest.values())) == 1
            agreed += int(agree)
        if len(rows) < recent:
            rows.append(
                IncidentComparison(
                    incident_id=inc.id, start_ts=inc.start_ts, layers=latest, agree=agree
                )
            )
    return Comparison(
        sources=sources,
        layers=layers,
        counts=counts,
        incidents_total=total,
        diagnosed={s: diagnosed.get(s, 0) for s in sources},
        compared=compared,
        agreed=agreed,
        incidents=rows,
    )


def get_overview(
    storage: Storage,
    thresholds: ThresholdsSettings,
    now: datetime,
    *,
    lookback_minutes: int = 60,
    recent_incidents: int = 5,
) -> Overview:
    """Fasst den aktuellen Stand zusammen: Gerät, Messreihen, Störungen.

    Args:
        storage: Nur lesend geöffnete Datenbank.
        thresholds: Aktuelle Schwellen.
        now: Jetzt.
        lookback_minutes: Rückblick für die Zähler je Messreihe (1 bis 10080).
        recent_incidents: So viele der neuesten Störungen mitliefern (0 bis 100).

    Raises:
        ValueError: Bei ungültigen Zahlen.
    """
    if not 1 <= lookback_minutes <= 7 * 24 * 60:
        raise ValueError("lookback_minutes muss zwischen 1 und 10080 liegen.")
    if not 0 <= recent_incidents <= 100:
        raise ValueError("recent_incidents muss zwischen 0 und 100 liegen.")

    last = storage.latest_measurement_ts()
    context = None
    if last is not None:
        [row] = storage.recent_measurements(limit=1)
        if row["context_id"] is not None:
            context = get_network_context(storage, int(row["context_id"]))

    stats: dict[tuple[str, str], StreamStats] = {}
    latest: dict[tuple[str, str], Measurement] = {}
    timeline: dict[tuple[str, str], list[str]] = {}
    symbols = {Assessment.CLEAN: "c", Assessment.ANOMALOUS: "a", Assessment.UNKNOWN: "u"}
    for m in storage.measurements_between(now - timedelta(minutes=lookback_minutes), now):
        state, found = assess(m, thresholds)
        count_round(stats, m, state, found)  # dieselbe Zählung wie bei rootping analyze
        latest[m.stream] = m  # nach Zeit sortiert: die letzte gewinnt
        timeline.setdefault(m.stream, []).append(symbols[state])
    states = [
        StreamState(
            probe=probe,
            target=target,
            latest=_measurement(latest[(probe, target)], thresholds),
            rounds=s.rounds,
            anomalous=s.anomalous,
            unknown=s.unknown,
            reasons=dict(s.metrics.most_common()),
            timeline="".join(timeline[(probe, target)]),
        )
        for (probe, target), s in sorted(stats.items())
    ]

    has_tables = storage.has_incident_tables()
    total = open_count = 0
    recent: list[IncidentOut] = []
    if has_tables:
        total, open_count = storage.incident_count()
        if recent_incidents:
            page = storage.incidents_page(recent_incidents)
            diagnoses = storage.diagnoses_for([inc.id for inc in page])
            recent = [_incident(inc, now, diagnoses.get(inc.id, [])) for inc in page]

    return Overview(
        now=now,
        first_ts=storage.earliest_measurement_ts(),
        last_ts=last,
        measurement_count=storage.measurement_count(),
        schema_version=storage.schema_version(),
        context=context,
        lookback_minutes=lookback_minutes,
        streams=states,
        has_incident_tables=has_tables,
        incidents_total=total,
        incidents_open=open_count,
        recent_incidents=recent,
        sources=[s.value for s in Source],
    )


def _percentile(sorted_values: Sequence[float], share: float) -> float | None:
    """Perzentil nach der Methode „nächster Rang“ (ohne Interpolation, gut erklärbar).

    Args:
        sorted_values: Aufsteigend sortierte Werte.
        share: Anteil zwischen 0 und 1, z. B. 0.95.

    Returns:
        Der kleinste Wert, den mindestens ``share`` aller Werte nicht überschreiten;
        ``None`` ohne Werte.
    """
    if not sorted_values:
        return None
    rank = max(1, math.ceil(share * len(sorted_values)))
    return sorted_values[rank - 1]


def _clip(start: datetime, end: datetime) -> tuple[datetime, bool]:
    """Kürzt den Beginn auf die letzten :data:`MAX_STATS_DAYS` Tage vor ``end``."""
    earliest = end - timedelta(days=MAX_STATS_DAYS)
    return (earliest, True) if start < earliest else (start, False)


def get_stream_stats(
    storage: Storage, thresholds: ThresholdsSettings, start: datetime, end: datetime
) -> StatisticsResult:
    """Berechnet Kennzahlen je Messreihe: Perzentile, Lag-Spitzen, Verlust, Anteil sauber.

    Args:
        storage: Nur lesend geöffnete Datenbank.
        thresholds: Aktuelle Schwellen (für „auffällig“ und „Spitze“).
        start: Beginn (mit Zeitzone); höchstens :data:`MAX_STATS_DAYS` Tage vor ``end``.
        end: Ende (mit Zeitzone).

    Returns:
        Kennzahlen je Messreihe.

    Raises:
        ValueError: Bei ungültigem Zeitfenster.
    """
    _check_window(start, end)
    start, clipped = _clip(start, end)
    grouped: dict[tuple[str, str], list[Measurement]] = {}
    for m in storage.measurements_between(start, end):
        grouped.setdefault(m.stream, []).append(m)

    rows: list[StreamStatistics] = []
    for (probe, target), items in sorted(grouped.items()):
        stats: dict[tuple[str, str], StreamStats] = {}
        for m in items:
            state, found = assess(m, thresholds)
            count_round(stats, m, state, found)
        counted = stats[(probe, target)]
        rated = counted.rounds - counted.unknown
        latency = sorted(m.latency_ms for m in items if m.latency_ms is not None)
        peaks = [m for m in items if m.max_ms is not None]
        peak_values = sorted(m.max_ms for m in peaks if m.max_ms is not None)
        worst = max(peaks, key=lambda m: m.max_ms or 0.0, default=None)
        limits = thresholds.for_probe(probe)
        spike_limit = limits.max_ms if limits is not None else None
        losses = [m.loss_pct for m in items if m.loss_pct is not None]
        jitter = sorted(m.jitter_ms for m in items if m.jitter_ms is not None)
        rows.append(
            StreamStatistics(
                probe=probe,
                target=target,
                rounds=counted.rounds,
                failed=sum(1 for m in items if not m.ok),
                anomalous=counted.anomalous,
                unknown=counted.unknown,
                clean_share=(rated - counted.anomalous) / rated if rated else None,
                latency_p50=_percentile(latency, 0.50),
                latency_p95=_percentile(latency, 0.95),
                latency_p99=_percentile(latency, 0.99),
                peak_p95=_percentile(peak_values, 0.95),
                peak_max=worst.max_ms if worst else None,
                peak_ts=worst.ts if worst else None,
                spikes=0 if spike_limit is None else sum(v > spike_limit for v in peak_values),
                loss_rounds=sum(1 for v in losses if v > 0),
                loss_avg=sum(losses) / len(losses) if losses else None,
                jitter_p95=_percentile(jitter, 0.95),
            )
        )
    return StatisticsResult(start=start, end=end, clipped=clipped, streams=rows)


def get_heatmap(
    storage: Storage,
    thresholds: ThresholdsSettings,
    start: datetime,
    end: datetime,
    *,
    probes: Sequence[str] = ("ping_gateway", "ping_internet", "dns_lookup"),
) -> Heatmap:
    """Zählt auffällige Runden nach Wochentag und Stunde in der Ortszeit des Rechners.

    Zeigt Muster wie „abends ab 20 Uhr hakt es“ (viele Nutzer im Netz des
    Providers) oder „nur werktags tagsüber“ (Störquelle im Haus).

    Args:
        storage: Nur lesend geöffnete Datenbank.
        thresholds: Aktuelle Schwellen.
        start: Beginn (mit Zeitzone); höchstens :data:`MAX_STATS_DAYS` Tage vor ``end``.
        end: Ende (mit Zeitzone).
        probes: Welche Messarten zählen (Standard: alle).

    Returns:
        Zwei 7×24-Tabellen: bewertbare und auffällige Runden.

    Raises:
        ValueError: Bei ungültigem Zeitfenster oder leerer Auswahl.
    """
    _check_window(start, end)
    if not probes:
        raise ValueError("Mindestens eine Messart wählen.")
    start, clipped = _clip(start, end)
    rounds = [[0] * 24 for _ in range(7)]
    anomalous = [[0] * 24 for _ in range(7)]
    wanted = set(probes)
    for m in storage.measurements_between(start, end):
        if m.probe not in wanted:
            continue
        state, _ = assess(m, thresholds)
        if state is Assessment.UNKNOWN:
            continue
        local = m.ts.astimezone()
        rounds[local.weekday()][local.hour] += 1
        if state is Assessment.ANOMALOUS:
            anomalous[local.weekday()][local.hour] += 1
    offset = end.astimezone().utcoffset() or timedelta(0)
    return Heatmap(
        start=start,
        end=end,
        clipped=clipped,
        probes=sorted(wanted),
        utc_offset_minutes=int(offset.total_seconds() // 60),
        rounds=rounds,
        anomalous=anomalous,
    )


__all__ = [
    "MAX_LIMIT",
    "compare_diagnoses",
    "get_diagnoses",
    "get_events",
    "get_heatmap",
    "get_incident",
    "get_measurements",
    "get_network_context",
    "get_overview",
    "get_rule_diagnosis",
    "get_series",
    "get_stream_stats",
    "list_incidents",
    "list_network_contexts",
    "violation_out",
]
