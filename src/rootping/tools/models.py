"""Rückgabetypen der Lese-Schicht: feste Pydantic-Modelle statt loser Dictionaries.

Jedes Werkzeug in :mod:`rootping.tools.read` gibt eines dieser Modelle zurück.
So ist an einer Stelle festgelegt, was Weboberfläche, Agent und MCP-Server zu
sehen bekommen. ``model.model_dump(mode="json")`` macht daraus JSON-taugliche
Daten; Zeitpunkte werden dabei ISO-8601-Text in UTC (``...Z``).

Neue Felder kommen **hinten** dazu und haben einen Standardwert, damit
bestehende Nutzer (z. B. die Weboberfläche) nicht brechen.
"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class _Out(BaseModel):
    """Gemeinsame Einstellungen: unveränderlich, unbekannte Felder sind ein Fehler."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class ViolationOut(_Out):
    """Ein Wert über seiner Schwelle oder ein Fehler.

    Attributes:
        metric: ``latency_ms``, ``max_ms``, ``loss_pct``, ``jitter_ms`` oder ``error``.
        value: Gemessener Wert bzw. Fehlercode.
        threshold: Überschrittene Schwelle (``None`` bei Fehlern).
        text: Kurz für Menschen, z. B. ``"Verlust 20 % > 0 %"``.
    """

    metric: str
    value: float | str
    threshold: float | None
    text: str


class MeasurementOut(_Out):
    """Eine Messrunde mit Bewertung nach den **aktuellen** Schwellen.

    Attributes:
        id: Nummer in der Datenbank (Belege von Diagnosen verweisen darauf).
        ts: Beginn der Runde.
        probe: Messart, z. B. ``ping_internet``.
        target: Ziel, z. B. ``1.1.1.1``.
        ok: Hat die Messung grundsätzlich funktioniert?
        latency_ms: Mittlere Antwortzeit (Ping) bzw. Antwortzeit (DNS).
        loss_pct: Paketverlust (nur Ping).
        jitter_ms: Schwankung (nur Ping).
        max_ms: Höchste Antwortzeit der Runde (nur Ping).
        error: Fester Fehlercode oder ``None``.
        context_id: Netzwerk-Kontext oder ``None``.
        assessment: ``clean``, ``anomalous`` oder ``unknown``.
        violations: Was die Runde auffällig macht.
    """

    id: int
    ts: datetime
    probe: str
    target: str
    ok: bool
    latency_ms: float | None
    loss_pct: float | None
    jitter_ms: float | None
    max_ms: float | None
    error: str | None
    context_id: int | None
    assessment: str
    violations: list[ViolationOut]


class LiveMeasurementOut(_Out):
    """Eine Messrunde, die ein Live-Werkzeug gerade gemessen hat (nicht gespeichert).

    Attributes:
        ts: Beginn der Runde.
        probe: Messart, z. B. ``ping_gateway``.
        target: Ziel.
        ok: Hat die Messung grundsätzlich funktioniert?
        latency_ms: Mittlere Antwortzeit (Ping) bzw. Antwortzeit (DNS).
        loss_pct: Paketverlust (nur Ping).
        jitter_ms: Schwankung (nur Ping).
        max_ms: Höchste Antwortzeit der Runde (nur Ping).
        error: Fester Fehlercode oder ``None``.
        assessment: ``clean``, ``anomalous`` oder ``unknown`` (aktuelle Schwellen).
        violations: Was die Runde auffällig macht.
    """

    ts: datetime
    probe: str
    target: str
    ok: bool
    latency_ms: float | None
    loss_pct: float | None
    jitter_ms: float | None
    max_ms: float | None
    error: str | None
    assessment: str
    violations: list[ViolationOut]


class MeasurementPage(_Out):
    """Eine Seite Messrunden, neueste zuerst.

    Attributes:
        start: Beginn des Zeitfensters.
        end: Ende des Zeitfensters.
        total: Passende Runden im ganzen Zeitfenster (nach Filtern).
        limit: Höchstzahl pro Seite.
        offset: Übersprungene Runden.
        items: Die Runden dieser Seite.
    """

    start: datetime
    end: datetime
    total: int
    limit: int
    offset: int
    items: list[MeasurementOut]


class NetworkContextOut(_Out):
    """Gerät und Netz, in dem gemessen wurde (Zeile in ``network_contexts``).

    Attributes:
        id: Nummer in der Datenbank.
        host: Rechnername (``""`` = unbekannt, alte Daten).
        local_ip: Eigene IPv4-Adresse zum Router (``""`` = unbekannt).
        gateway: Heimrouter.
        interface: Netzwerkkarte zum Heimrouter.
        vpn: VPN-Adapter oder ``""``.
        first_seen: Wann der Kontext zum ersten Mal auftrat.
        measurements: Anzahl Messungen in diesem Kontext (``None`` = nicht gezählt).
        first_ts: Erste Messung in diesem Kontext.
        last_ts: Letzte Messung in diesem Kontext.
    """

    id: int
    host: str
    local_ip: str
    gateway: str
    interface: str
    vpn: str
    first_seen: datetime
    measurements: int | None = None
    first_ts: datetime | None = None
    last_ts: datetime | None = None


class EventOut(_Out):
    """Ein Ereignis: Messlücke, Netzwechsel, Start oder Stopp des Messdiensts.

    Attributes:
        id: Nummer in der Datenbank.
        ts: Zeitpunkt.
        type: ``gap``, ``network_change``, ``service_start`` oder ``service_stop``.
        context_id: Betroffener Netzwerk-Kontext oder ``None``.
        details: Zusätzliche Angaben, je nach Art.
    """

    id: int
    ts: datetime
    type: str
    context_id: int | None
    details: dict[str, Any]


class DiagnosisOut(_Out):
    """Eine Diagnose von den Regeln (``rules``) oder vom KI-Agenten (``agent``).

    Attributes:
        id: Nummer in der Datenbank.
        incident_id: Zu welcher Störung.
        source: Wer diagnostiziert hat.
        layer: Hauptursache, z. B. ``heimnetz`` oder ``dns``.
        other_layers: Weitere gleichzeitige Ursachen.
        cause: Ursache in einem Satz.
        confidence: Sicherheit 0 bis 1 oder ``None``.
        evidence: Belege, je ``{"measurement_id": int | None, "note": str}``.
        recommendation: Was man tun kann.
        model: Nur Agent: Modell.
        tokens_in: Nur Agent: Eingabe-Tokens.
        tokens_out: Nur Agent: Ausgabe-Tokens.
        cost_usd: Nur Agent: Kosten.
        duration_ms: Dauer der Diagnose.
        created_ts: Zeitpunkt der Diagnose.
        details: Nur Agent: wie die Diagnose entstand (Werkzeugaufrufe, Tokens,
            SDK-Version, ``docs/agent.md``); leer bei den Regeln.
    """

    id: int
    incident_id: int
    source: str
    layer: str
    other_layers: list[str]
    cause: str
    confidence: float | None
    evidence: list[dict[str, Any]]
    recommendation: str
    model: str | None
    tokens_in: int | None
    tokens_out: int | None
    cost_usd: float | None
    duration_ms: int
    created_ts: datetime
    details: dict[str, Any] = {}


class IncidentOut(_Out):
    """Eine Störung mit ihren Diagnosen.

    Attributes:
        id: Nummer in der Datenbank.
        start_ts: Erste auffällige Runde der auslösenden Messreihe.
        end_ts: Ende oder ``None``, solange sie andauert.
        end_reason: ``resolved``, ``gap``, ``network_change``, ``service_stop`` oder ``None``.
        is_open: Dauert die Störung noch an?
        duration_s: Dauer in Sekunden (bei offenen Störungen bis „jetzt“).
        trigger: Was die Erkennung ausgelöst hat (``docs/erkennung.md``).
        context_id: Netzwerk-Kontext oder ``None``.
        diagnoses: Alle Diagnosen, älteste zuerst, aus allen Quellen.
    """

    id: int
    start_ts: datetime
    end_ts: datetime | None
    end_reason: str | None
    is_open: bool
    duration_s: float
    trigger: dict[str, Any]
    context_id: int | None
    diagnoses: list[DiagnosisOut]


class IncidentList(_Out):
    """Eine Seite Störungen, neueste zuerst.

    Attributes:
        total: Alle Störungen in der Datenbank.
        open: Davon noch offen.
        limit: Höchstzahl pro Seite.
        offset: Übersprungene Störungen.
        items: Die Störungen dieser Seite.
    """

    total: int
    open: int
    limit: int
    offset: int
    items: list[IncidentOut]


class IncidentDetail(_Out):
    """Eine Störung mit allem, was man zum Verstehen braucht.

    Messrunden sind nicht enthalten, weil eine lange Störung Tausende hätte.
    Das Zeitfenster ``window_start`` bis ``window_end`` ist das Fenster der
    Regel-Diagnose; die Runden darin liefert :func:`rootping.tools.read.get_measurements`.

    Attributes:
        incident: Die Störung mit Diagnosen.
        context: Gerät und Netz oder ``None``.
        window_start: Beginn des Diagnose-Fensters.
        window_end: Ende des Diagnose-Fensters (bei offenen Störungen „jetzt“).
        events: Ereignisse im Fenster.
    """

    incident: IncidentOut
    context: NetworkContextOut | None
    window_start: datetime
    window_end: datetime
    events: list[EventOut]


class StreamState(_Out):
    """Stand einer Messreihe (Probe und Ziel) für die Übersicht.

    Attributes:
        probe: Messart.
        target: Ziel.
        latest: Letzte Runde der Messreihe.
        rounds: Runden im Rückblick-Zeitraum.
        anomalous: Davon auffällig.
        unknown: Davon nicht bewertbar.
        reasons: Wie oft welche Kennzahl auffiel, Fehler als ``error:<code>``.
        timeline: Bewertung jeder Runde im Rückblick-Zeitraum, älteste zuerst, ein
            Zeichen pro Runde: ``c`` sauber, ``a`` auffällig, ``u`` nicht bewertbar.
            Kompakt genug für einen Zustandsstreifen in der Oberfläche.
    """

    probe: str
    target: str
    latest: MeasurementOut
    rounds: int
    anomalous: int
    unknown: int
    reasons: dict[str, int]
    timeline: str = ""


class Overview(_Out):
    """Alles für die Startseite: Gerät, aktueller Stand, Störungen.

    Attributes:
        now: Zeitpunkt der Abfrage.
        first_ts: Älteste Messung oder ``None``.
        last_ts: Neueste Messung oder ``None``.
        measurement_count: Alle gespeicherten Messrunden.
        schema_version: Version des Datenbankschemas.
        context: Gerät und Netz der neuesten Messung oder ``None``.
        lookback_minutes: Zeitraum für ``streams[].rounds`` usw.
        streams: Stand je Messreihe, die im Rückblick-Zeitraum gemessen wurde.
        has_incident_tables: Gibt es schon Tabellen für Störungen (Schema ab 2)?
        incidents_total: Alle Störungen.
        incidents_open: Offene Störungen.
        recent_incidents: Die neuesten Störungen.
        sources: Bekannte Quellen von Diagnosen, z. B. ``["rules", "agent"]``.
    """

    now: datetime
    first_ts: datetime | None
    last_ts: datetime | None
    measurement_count: int
    schema_version: int
    context: NetworkContextOut | None
    lookback_minutes: int
    streams: list[StreamState]
    has_incident_tables: bool
    incidents_total: int
    incidents_open: int
    recent_incidents: list[IncidentOut]
    sources: list[str]


class Series(_Out):
    """Verdichteter Verlauf einer Messreihe, spaltenweise (gut für Diagramme).

    Alle Listen sind gleich lang; Index ``i`` gehört zum Abschnitt ``t[i]``.
    ``None`` heißt: kein Wert in diesem Abschnitt (z. B. nur Fehler).

    Attributes:
        probe: Messart.
        target: Ziel.
        t: Beginn jedes Abschnitts in Unix-Sekunden.
        rounds: Runden pro Abschnitt.
        failed: Runden mit ``ok = 0`` pro Abschnitt.
        latency_avg: Mittel der Antwortzeit.
        latency_max: Höchste mittlere Antwortzeit einer Runde (DNS: höchste Antwortzeit).
        max_ms: Höchste Einzel-Antwortzeit (nur Ping).
        loss_avg: Mittlerer Verlust in Prozent (nur Ping).
        loss_max: Höchster Verlust einer Runde (nur Ping).
        jitter_avg: Mittlere Schwankung (nur Ping).
    """

    probe: str
    target: str
    t: list[int]
    rounds: list[int]
    failed: list[int]
    latency_avg: list[float | None]
    latency_max: list[float | None]
    max_ms: list[float | None]
    loss_avg: list[float | None]
    loss_max: list[float | None]
    jitter_avg: list[float | None]


class SeriesResult(_Out):
    """Verlauf aller Messreihen in einem Zeitfenster plus Störungen und Ereignisse darin.

    Attributes:
        start: Beginn des Zeitfensters.
        end: Ende des Zeitfensters.
        bucket_seconds: Länge eines Abschnitts.
        series: Eine Reihe pro Messreihe, sortiert nach Probe und Ziel.
        incidents: Störungen, die das Zeitfenster berühren (ohne Diagnosen).
        events: Ereignisse im Zeitfenster.
        thresholds: Aktuelle Schwellen je Probe, z. B. ``{"dns_lookup": {"latency_ms": 100}}``.
    """

    start: datetime
    end: datetime
    bucket_seconds: int
    series: list[Series]
    incidents: list[IncidentOut]
    events: list[EventOut]
    thresholds: dict[str, dict[str, float | None]]


class IncidentComparison(_Out):
    """Eine Störung im Vergleich der Quellen.

    Attributes:
        incident_id: Die Störung.
        start_ts: Ihr Beginn.
        layers: Schicht der neuesten Diagnose je Quelle; fehlende Quellen fehlen.
        agree: ``True``/``False``, wenn mindestens zwei Quellen diagnostiziert
            haben, sonst ``None``.
    """

    incident_id: int
    start_ts: datetime
    layers: dict[str, str]
    agree: bool | None


class Comparison(_Out):
    """Regeln gegen KI: welche Schicht wie oft, und wo sie sich einig sind.

    Attributes:
        sources: Bekannte Quellen in fester Reihenfolge.
        layers: Bekannte Schichten in fester Reihenfolge.
        counts: Anzahl Diagnosen je Quelle und Schicht.
        incidents_total: Alle Störungen.
        diagnosed: Störungen mit mindestens einer Diagnose je Quelle.
        compared: Störungen, zu denen mindestens zwei Quellen diagnostiziert haben.
        agreed: Davon mit gleicher Schicht.
        incidents: Die neuesten Störungen im Vergleich.
    """

    sources: list[str]
    layers: list[str]
    counts: dict[str, dict[str, int]]
    incidents_total: int
    diagnosed: dict[str, int]
    compared: int
    agreed: int
    incidents: list[IncidentComparison]


class StreamStatistics(_Out):
    """Kennzahlen einer Messreihe über ein Zeitfenster (für „Wie gut war die Leitung?“).

    Perzentile beschreiben, wie es sich anfühlt: p50 ist der typische Wert,
    p95 der Wert, den 5 % der Runden überschreiten, p99 die seltenen Ausreißer.
    Für Online-Spiele zählen vor allem p95/p99 und die Spitzen.

    Attributes:
        probe: Messart.
        target: Ziel.
        rounds: Alle Runden.
        failed: Runden mit ``ok = 0``.
        anomalous: Auffällige Runden (aktuelle Schwellen).
        unknown: Nicht bewertbare Runden.
        clean_share: Anteil unauffälliger an den bewertbaren Runden (0 bis 1, ``None`` ohne Runden).
        latency_p50: Typische Antwortzeit (Median der Runden-Mittel).
        latency_p95: 95. Perzentil der Runden-Mittel.
        latency_p99: 99. Perzentil der Runden-Mittel.
        peak_p95: 95. Perzentil der höchsten Einzel-Antwort je Runde (nur Ping).
        peak_max: Höchste Einzel-Antwort im Zeitfenster (nur Ping).
        peak_ts: Wann ``peak_max`` gemessen wurde.
        spikes: Runden mit einer Einzel-Antwort über der Schwelle ``max_ms`` (Lag-Spitzen).
        loss_rounds: Runden mit Paketverlust über 0 % (nur Ping).
        loss_avg: Mittlerer Verlust in Prozent (nur Ping).
        jitter_p95: 95. Perzentil der Schwankung (nur Ping).
    """

    probe: str
    target: str
    rounds: int
    failed: int
    anomalous: int
    unknown: int
    clean_share: float | None
    latency_p50: float | None
    latency_p95: float | None
    latency_p99: float | None
    peak_p95: float | None
    peak_max: float | None
    peak_ts: datetime | None
    spikes: int
    loss_rounds: int
    loss_avg: float | None
    jitter_p95: float | None


class StatisticsResult(_Out):
    """Kennzahlen aller Messreihen in einem Zeitfenster.

    Attributes:
        start: Tatsächlicher Beginn (lange Zeitfenster werden gekürzt, siehe ``clipped``).
        end: Ende des Zeitfensters.
        clipped: ``True``, wenn der Beginn auf die letzten ``MAX_STATS_DAYS`` Tage gekürzt wurde.
        streams: Eine Zeile pro Messreihe, sortiert nach Probe und Ziel.
    """

    start: datetime
    end: datetime
    clipped: bool
    streams: list[StreamStatistics]


class Heatmap(_Out):
    """Auffällige Runden nach Wochentag und Uhrzeit (Ortszeit des Rechners): „Wann hakt es?“.

    ``rounds[d][h]`` und ``anomalous[d][h]`` zählen Runden am Wochentag ``d``
    (0 = Montag … 6 = Sonntag) in der Stunde ``h`` (0 bis 23).

    Attributes:
        start: Tatsächlicher Beginn (lange Zeitfenster werden gekürzt).
        end: Ende des Zeitfensters.
        clipped: ``True``, wenn der Beginn gekürzt wurde.
        probes: Welche Messarten gezählt wurden.
        utc_offset_minutes: Abstand der Ortszeit zu UTC am Ende des Fensters (zur Anzeige).
        rounds: Bewertbare Runden je Wochentag und Stunde.
        anomalous: Davon auffällig.
    """

    start: datetime
    end: datetime
    clipped: bool
    probes: list[str]
    utc_offset_minutes: int
    rounds: list[list[int]]
    anomalous: list[list[int]]
