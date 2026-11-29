"""Der Analyse-Motor: liest neue Zeilen aus der Datenbank und verbindet die drei Schritte.

Ablauf bei jedem Aufruf von :meth:`Analyzer.process_new`:

1. Neue Messungen (und Ereignisse) seit dem letzten Aufruf lesen.
2. Jede Messung mit Stufe 1 bewerten (``anomaly.assess``) und an den
   Detektor geben (``detector.IncidentDetector``). Ereignisse wie Messlücken
   gehen ebenfalls an den Detektor.
3. Aktionen des Detektors (Störung beginnt/endet) an die **Senke** geben.
4. Für jede Störung, deren Zeitfenster vollständig gespeichert ist, die
   Regel-Diagnose (``rules.diagnose``) erstellen und ebenfalls an die Senke geben.

**Live und nachträglich mit demselben Code** (ADR-013): Im Messdienst ist die
Senke die Datenbank selbst (:class:`~rootping.storage.Storage`), der Motor
läuft nach jeder gespeicherten Runde. Bei ``rootping analyze`` ist die Senke
eine :class:`MemorySink`: Die Datenbank wird nur gelesen, Ergebnisse werden
nur angezeigt. So kann man neue Schwellen an alten Daten ausprobieren, ohne
etwas zu verändern.

Reihenfolge: Innerhalb eines gelesenen Stapels werden Messungen und Ereignisse
nach ihrem Zeitstempel verarbeitet. Eine Ping-Runde wird erst nach etwa 10 s
gespeichert (ihr Zeitstempel ist der Beginn), eine DNS-Runde sofort. Der
Detektor zählt deshalb pro Messreihe und kommt mit dieser Verschiebung zurecht.
"""

import logging
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, Protocol

from rootping.analysis import rules as rules_module
from rootping.analysis.anomaly import ThresholdsSettings, assess
from rootping.analysis.detector import Closed, IncidentDetector, IncidentSettings, Opened
from rootping.analysis.model import (
    Assessment,
    Diagnosis,
    EndReason,
    Event,
    Incident,
    Measurement,
    Source,
    Violation,
)
from rootping.analysis.rules import RulesSettings
from rootping.storage import Storage
from rootping.timeutil import from_iso, utc_now

log = logging.getLogger(__name__)

BATCH_SIZE = 2000
"""So viele Messungen werden pro Abfrage gelesen (begrenzt den Speicher beim Nachspielen)."""


class IncidentSink(Protocol):
    """Wohin Störungen und Diagnosen gehen. ``Storage`` und :class:`MemorySink` erfüllen das."""

    def open_incident(
        self, start_ts: datetime, trigger: dict[str, Any], context_id: int | None
    ) -> int:
        """Speichert eine neue Störung und gibt ihre ID zurück."""
        ...

    def close_incident(self, incident_id: int, end_ts: datetime, reason: EndReason) -> None:
        """Beendet eine Störung."""
        ...

    def add_diagnosis(self, diagnosis: Diagnosis) -> int:
        """Speichert eine Diagnose und gibt ihre ID zurück."""
        ...


class MemorySink:
    """Senke, die nichts speichert, sondern alles im Speicher sammelt (``rootping analyze``).

    Attributes:
        incidents: Alle Störungen nach ID.
        diagnoses: Alle Diagnosen in der Reihenfolge ihrer Entstehung.
    """

    def __init__(self) -> None:
        """Startet leer."""
        self.incidents: dict[int, Incident] = {}
        self.diagnoses: list[Diagnosis] = []

    def open_incident(
        self, start_ts: datetime, trigger: dict[str, Any], context_id: int | None
    ) -> int:
        """Merkt sich eine neue Störung; IDs zählen ab 1."""
        incident_id = len(self.incidents) + 1
        self.incidents[incident_id] = Incident(incident_id, start_ts, trigger, context_id)
        return incident_id

    def close_incident(self, incident_id: int, end_ts: datetime, reason: EndReason) -> None:
        """Trägt Ende und Grund bei der Störung ein."""
        self.incidents[incident_id] = replace(
            self.incidents[incident_id], end_ts=end_ts, end_reason=reason
        )

    def add_diagnosis(self, diagnosis: Diagnosis) -> int:
        """Merkt sich eine Diagnose; IDs zählen ab 1."""
        diagnosis = replace(diagnosis, id=len(self.diagnoses) + 1)
        self.diagnoses.append(diagnosis)
        return diagnosis.id or 0


@dataclass(frozen=True)
class Notice:
    """Meldung des Motors für Menschen (Konsole von ``rootping run`` und ``analyze``).

    Attributes:
        kind: ``"opened"``, ``"closed"`` oder ``"diagnosed"``.
        incident: Die betroffene Störung (Stand nach der Änderung).
        diagnosis: Bei ``"diagnosed"`` die neue Diagnose.
    """

    kind: str
    incident: Incident
    diagnosis: Diagnosis | None = None


@dataclass
class StreamStats:
    """Zähler pro Messreihe über alles, was der Motor gesehen hat (für ``analyze``).

    Attributes:
        rounds: Alle Runden.
        anomalous: Davon auffällig.
        unknown: Davon nicht bewertbar.
        metrics: Wie oft welche Kennzahl bzw. welcher Fehler auffiel.
    """

    rounds: int = 0
    anomalous: int = 0
    unknown: int = 0
    metrics: Counter[str] = field(default_factory=Counter[str])


def count_round(
    stats: dict[tuple[str, str], StreamStats],
    m: Measurement,
    state: Assessment,
    found: list[Violation],
) -> None:
    """Zählt eine bewertete Runde in ``stats`` (pro Messreihe).

    Args:
        stats: Zähler, werden verändert.
        m: Die Runde.
        state: Ihre Bewertung.
        found: Ihre Verletzungen; Fehler werden als ``"error:<code>"`` gezählt.
    """
    s = stats.setdefault(m.stream, StreamStats())
    s.rounds += 1
    if state is Assessment.UNKNOWN:
        s.unknown += 1
    elif state is Assessment.ANOMALOUS:
        s.anomalous += 1
        s.metrics.update(v.metric if v.metric != "error" else f"error:{v.value}" for v in found)


class Analyzer:
    """Liest neue Zeilen aus der Datenbank, erkennt Störungen und diagnostiziert sie.

    Verwendung im Messdienst::

        analyzer = Analyzer(storage, storage, settings=..., round_lag_seconds=36)
        analyzer.resume()          # einmal beim Start
        analyzer.process_new()     # nach jeder gespeicherten Runde

    Verwendung zum Nachspielen (nur lesend)::

        sink = MemorySink()
        analyzer = Analyzer(read_only_storage, sink, ...)
        analyzer.start_at(since)
        analyzer.process_new()
        analyzer.finish()
    """

    def __init__(
        self,
        storage: Storage,
        sink: IncidentSink,
        *,
        thresholds: ThresholdsSettings,
        incidents: IncidentSettings,
        rules: RulesSettings,
        round_lag_seconds: float,
        on_notice: Callable[[Notice], None] | None = None,
    ) -> None:
        """Bereitet den Motor vor; gelesen wird erst mit :meth:`process_new`.

        Args:
            storage: Datenbank zum Lesen der Messungen und Ereignisse.
            sink: Wohin Störungen und Diagnosen geschrieben werden.
            thresholds: Abschnitt ``[thresholds]``.
            incidents: Abschnitt ``[incidents]``.
            rules: Abschnitt ``[rules]``.
            round_lag_seconds: So lange kann es höchstens dauern, bis eine Runde
                nach ihrem Beginn gespeichert ist (``interval + 2 × timeout`` der
                langsamsten Probe). Die Diagnose wartet so lange zusätzlich.
            on_notice: Optionaler Aufruf für jede Meldung (z. B. Ausgabe in der Konsole).
        """
        self._storage = storage
        self._sink = sink
        self._thresholds = thresholds
        self._rules = rules
        self._lag = timedelta(seconds=round_lag_seconds)
        self._on_notice = on_notice
        self._detector = IncidentDetector(incidents)
        self._measurement_cursor = 0
        self._event_cursor = 0
        self._open: Incident | None = None
        self._pending: dict[int, Incident] = {}
        self._max_ts: datetime | None = None
        self.stats: dict[tuple[str, str], StreamStats] = {}
        """Zähler pro Messreihe (Probe, Ziel), siehe :class:`StreamStats`."""

    # --- Start ------------------------------------------------------------------

    def resume(self) -> None:
        """Start im Messdienst: Altlasten aufräumen und ab den neuesten Zeilen weiterlesen.

        - Eine Störung, die beim letzten Lauf offen blieb (Absturz, Strg+C), wird
          mit dem Zeitpunkt der letzten Messung und ``service_stop`` beendet.
        - Störungen ohne Regel-Diagnose (z. B. Dienst vor der Diagnose beendet)
          werden jetzt diagnostiziert.
        - Danach wird nur noch gelesen, was ab jetzt neu gespeichert wird. Ältere
          Messungen lassen sich mit ``rootping analyze`` nachträglich auswerten.
        """
        last_ts = self._storage.latest_measurement_ts()
        for inc in self._storage.open_incidents():
            end = max(last_ts, inc.start_ts) if last_ts else inc.start_ts
            self._sink.close_incident(inc.id, end, EndReason.SERVICE_STOP)
            log.info("Störung #%d aus dem letzten Lauf beendet (service_stop)", inc.id)
        for inc in self._storage.incidents_without_diagnosis(Source.RULES):
            self._pending[inc.id] = inc
        self._measurement_cursor, self._event_cursor = self._storage.last_ids()
        self._diagnose_due(final=True)

    def start_at(self, since: datetime | None) -> None:
        """Start zum Nachspielen: ab ``since`` lesen (``None`` = von Anfang an)."""
        if since is None:
            self._measurement_cursor, self._event_cursor = 0, 0
        else:
            self._measurement_cursor = self._storage.first_id_since(since)
            self._event_cursor = self._storage.event_id_before(since)

    # --- Verarbeitung -------------------------------------------------------------

    def process_new(self) -> None:
        """Verarbeitet alle neu gespeicherten Messungen und Ereignisse."""
        while batch := self._storage.measurements_after(self._measurement_cursor, BATCH_SIZE):
            self._measurement_cursor = batch[-1].id
            until = max(m.ts for m in batch)
            # Ereignisse bis zum Ende des Stapels, in ID-Reihenfolge ohne Lücke:
            # So wird keines übersprungen, auch wenn die Uhr einmal zurückspringt.
            events: list[Event] = []
            for e in self._storage.events_after(self._event_cursor):
                if e.ts > until:
                    break
                events.append(e)
            self._process(batch, events)
            self._diagnose_due(final=False)
        # Ereignisse ohne nachfolgende Messung (z. B. service_stop am Ende).
        if events := self._storage.events_after(self._event_cursor):
            self._process([], events)
            self._diagnose_due(final=False)

    def finish(self) -> None:
        """Ende beim Nachspielen: offene Störungen bleiben offen, wartende werden diagnostiziert.

        Für die letzte Störung reichen die Daten dann evtl. nicht für das ganze
        Zeitfenster; diagnostiziert wird mit dem, was da ist.
        """
        self._diagnose_due(final=True)

    def _process(self, batch: list[Measurement], events: list[Event]) -> None:
        """Verarbeitet einen Stapel nach Zeitstempel; Ereignisse vor Messungen gleicher Zeit."""
        items: list[tuple[datetime, int, int, Measurement | Event]] = [
            (e.ts, 0, e.id, e) for e in events
        ]
        items += [(m.ts, 1, m.id, m) for m in batch]
        items.sort(key=lambda item: item[:3])
        for _, _, _, item in items:
            if isinstance(item, Event):
                self._event_cursor = max(self._event_cursor, item.id)
                self._apply(self._detector.feed_event(item))
                continue
            state, found = assess(item, self._thresholds)
            count_round(self.stats, item, state, found)
            if self._max_ts is None or item.ts > self._max_ts:
                self._max_ts = item.ts
            self._apply(self._detector.feed(item, state, found))

    def _apply(self, actions: list[Opened | Closed]) -> None:
        """Gibt Aktionen des Detektors an die Senke weiter."""
        for action in actions:
            if isinstance(action, Opened):
                incident_id = self._sink.open_incident(
                    action.start_ts, action.trigger, action.context_id
                )
                inc = Incident(incident_id, action.start_ts, action.trigger, action.context_id)
                self._open = inc
                self._pending[incident_id] = inc
                log.info("Störung #%d beginnt (%s)", incident_id, action.trigger.get("rule"))
                self._notify(Notice("opened", inc))
            elif self._open is not None:
                self._sink.close_incident(self._open.id, action.end_ts, action.reason)
                inc = replace(self._open, end_ts=action.end_ts, end_reason=action.reason)
                if inc.id in self._pending:
                    self._pending[inc.id] = inc
                self._open = None
                log.info("Störung #%d endet (%s)", inc.id, action.reason)
                self._notify(Notice("closed", inc))

    # --- Diagnose -------------------------------------------------------------------

    def _diagnose_due(self, *, final: bool) -> None:
        """Diagnostiziert alle wartenden Störungen, deren Zeitfenster vollständig ist.

        Vollständig heißt: Es wurde eine Messung gesehen, die mindestens
        ``round_lag_seconds`` nach dem Ende des Zeitfensters liegt (dann sind
        auch langsame Runden gespeichert), oder die Störung wurde durch
        Messlücke, Netzwechsel oder Stopp beendet, oder ``final`` ist gesetzt.
        """
        for incident_id, inc in list(self._pending.items()):
            _, end = rules_module.diagnosis_window(inc.start_ts, _detected(inc), self._rules)
            complete = self._max_ts is not None and self._max_ts >= end + self._lag
            # Nach Lücke, Netzwechsel oder Stopp kommen keine passenden Messungen mehr.
            cut_off = inc.end_reason is not None and inc.end_reason is not EndReason.RESOLVED
            if final or complete or cut_off:
                del self._pending[incident_id]
                self.diagnose(inc)

    def diagnose(self, inc: Incident) -> Diagnosis:
        """Erstellt die Regel-Diagnose für eine Störung und gibt sie an die Senke.

        Args:
            inc: Die Störung.

        Returns:
            Die gespeicherte Diagnose.
        """
        started = time.perf_counter()
        detected = _detected(inc)
        start, end = rules_module.diagnosis_window(inc.start_ts, detected, self._rules)
        window = [
            m
            for m in self._storage.measurements_between(start, end)
            if m.context_id == inc.context_id
        ]
        context = self._storage.context(inc.context_id)
        result = rules_module.diagnose(
            window,
            self._thresholds,
            self._rules,
            detected_ts=detected,
            gateway=context.gateway if context else None,
            vpn=context.vpn if context else "",
        )
        diagnosis = Diagnosis(
            incident_id=inc.id,
            source=Source.RULES,
            layer=result.layer,
            cause=result.cause,
            recommendation=result.recommendation,
            confidence=result.confidence,
            evidence=result.evidence,
            duration_ms=round((time.perf_counter() - started) * 1000),
            created_ts=utc_now(),
        )
        diagnosis = replace(diagnosis, id=self._sink.add_diagnosis(diagnosis))
        log.info("Störung #%d: Regel-Diagnose %s", inc.id, result.layer)
        self._notify(Notice("diagnosed", inc, diagnosis))
        return diagnosis

    def _notify(self, notice: Notice) -> None:
        """Ruft ``on_notice`` auf, falls gesetzt."""
        if self._on_notice is not None:
            self._on_notice(notice)


def _detected(inc: Incident) -> datetime:
    """Zeitpunkt der auslösenden Runde aus ``trigger`` (ersatzweise der Beginn)."""
    value = inc.trigger.get("detected_ts")
    return from_iso(value) if isinstance(value, str) else inc.start_ts
