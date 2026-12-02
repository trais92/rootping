"""Stufe 2: Wann beginnt und endet eine Störung?

Der :class:`IncidentDetector` ist eine Zustandsmaschine ohne Datenbank. Er
bekommt bewertete Messrunden und Ereignisse (Messlücke, Netzwechsel, Start und
Ende des Messdiensts) und antwortet mit Aktionen: :class:`Opened` oder
:class:`Closed`. Was mit den Aktionen passiert (speichern, nur anzeigen),
entscheidet ``engine``. Regeln im Detail: ``docs/erkennung.md``.

Kurzfassung:

- Gezählt wird **pro Messreihe** (Probe + Ziel), z. B. ``ping_internet → 1.1.1.1``.
- **Öffnen**, wenn eine Messreihe ``open_consecutive`` auffällige Runden
  hintereinander hat (anhaltend) oder ``open_burst_count`` auffällige Runden
  innerhalb von ``open_burst_seconds`` (gehäuft).
- Es gibt höchstens **eine** offene Störung. Weitere auffällige Messreihen
  gehören zu ihr, denn ein Problem im Heimnetz macht auch Internet und DNS
  auffällig. Welche Schicht schuld ist, entscheidet danach die Regel-Baseline.
- **Schließen**, wenn jede beteiligte Messreihe ``close_clean_rounds``
  unauffällige Runden hintereinander hatte (Hysterese gegen Flattern).
- Messlücke, Netzwechsel, Start oder Ende des Diensts beenden eine offene
  Störung sofort und setzen alle Zähler zurück. Danach werden Runden
  ``settle_seconds`` lang nicht bewertet (das Netz „kommt erst an“).
"""

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from rootping.analysis.model import Assessment, EndReason, Event, Measurement, Violation
from rootping.timeutil import to_iso


class IncidentSettings(BaseModel):
    """Abschnitt ``[incidents]``: wann eine Störung beginnt und endet.

    Attributes:
        enabled: Störungserkennung im Messdienst (``rootping run``) an oder aus.
            ``rootping status`` und ``rootping analyze`` funktionieren immer.
        open_consecutive: So viele auffällige Runden hintereinander öffnen eine
            Störung (anhaltend; bei Ping mit 10 s pro Runde ≈ 30 s).
        open_burst_count: So viele auffällige Runden innerhalb von
            ``open_burst_seconds`` öffnen eine Störung (gehäuft, z. B. ein kurzer
            Lag alle 30 s).
        open_burst_seconds: Zeitfenster für ``open_burst_count`` in Sekunden.
        close_clean_rounds: So viele unauffällige Runden hintereinander braucht
            jede beteiligte Messreihe, damit die Störung endet.
        settle_seconds: Nach Start, Messlücke oder Netzwechsel werden Runden so
            lange nicht bewertet.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: bool = True
    open_consecutive: int = Field(default=3, ge=1)
    open_burst_count: int = Field(default=4, ge=1)
    open_burst_seconds: float = Field(default=120, gt=0)
    close_clean_rounds: int = Field(default=6, ge=1)
    settle_seconds: float = Field(default=20, ge=0)


@dataclass(frozen=True)
class Opened:
    """Aktion: Eine Störung beginnt.

    Attributes:
        start_ts: Erste auffällige Runde der auslösenden Messreihe.
        trigger: JSON-taugliche Beschreibung des Auslösers (``docs/erkennung.md``).
        context_id: Netzwerk-Kontext der auslösenden Runde.
    """

    start_ts: datetime
    trigger: dict[str, Any]
    context_id: int | None


@dataclass(frozen=True)
class Closed:
    """Aktion: Die offene Störung endet.

    Attributes:
        end_ts: Ende der Störung (siehe ``docs/erkennung.md``, „Ende einer Störung“).
        reason: Warum sie endet.
    """

    end_ts: datetime
    reason: EndReason


type Action = Opened | Closed
"""Was der Detektor als Antwort auf eine Runde oder ein Ereignis meldet."""


EVENT_REASONS = {
    "gap": EndReason.GAP,
    "network_change": EndReason.NETWORK_CHANGE,
    "service_start": EndReason.SERVICE_STOP,
    "service_stop": EndReason.SERVICE_STOP,
}
"""Ereignisse, die eine offene Störung beenden und alle Zähler zurücksetzen."""


@dataclass
class _Stream:
    """Zähler einer Messreihe (Probe + Ziel)."""

    consecutive: list[Measurement] = field(default_factory=list[Measurement])
    """Die aktuelle Folge auffälliger Runden hintereinander."""
    recent: deque[Measurement] = field(default_factory=deque[Measurement])
    """Auffällige Runden im Zeitfenster ``open_burst_seconds``."""
    clean_streak: int = 0
    """Unauffällige Runden seit der letzten auffälligen."""
    recovered_ts: datetime | None = None
    """Erste unauffällige Runde nach der letzten auffälligen."""


@dataclass
class _Open:
    """Die gerade offene Störung."""

    involved: set[tuple[str, str]]
    """Messreihen, die während der Störung auffällig waren."""


class IncidentDetector:
    """Erkennt Beginn und Ende von Störungen aus bewerteten Messrunden.

    Verwendung::

        detector = IncidentDetector(settings)
        for action in detector.feed(measurement, assessment, violations):
            ...  # Opened oder Closed
    """

    def __init__(self, settings: IncidentSettings) -> None:
        """Startet ohne offene Störung und ohne Vorgeschichte.

        Args:
            settings: Abschnitt ``[incidents]`` der Konfiguration.
        """
        self._settings = settings
        self._streams: dict[tuple[str, str], _Stream] = {}
        self._open: _Open | None = None
        self._ignore_before: datetime | None = None
        self._last_ts: datetime | None = None

    @property
    def is_open(self) -> bool:
        """Ob gerade eine Störung offen ist."""
        return self._open is not None

    def feed(self, m: Measurement, assessment: Assessment, found: list[Violation]) -> list[Action]:
        """Verarbeitet eine bewertete Messrunde.

        Args:
            m: Die Messrunde.
            assessment: Ergebnis von ``anomaly.assess``.
            found: Die Verletzungen aus ``anomaly.assess`` (für den Auslöser).

        Returns:
            Keine, eine oder (selten) zwei Aktionen.
        """
        if self._ignore_before is not None and m.ts < self._ignore_before:
            return []  # Einschwingzeit nach Start, Lücke oder Netzwechsel
        if self._last_ts is None or m.ts > self._last_ts:
            self._last_ts = m.ts
        if assessment is Assessment.UNKNOWN:
            return []
        stream = self._streams.setdefault(m.stream, _Stream())
        if assessment is Assessment.CLEAN:
            return self._clean(m, stream)
        return self._anomalous(m, stream, found)

    def feed_event(self, event: Event) -> list[Action]:
        """Verarbeitet ein Ereignis (Messlücke, Netzwechsel, Start/Ende des Diensts).

        Args:
            event: Das Ereignis. Unbekannte Typen werden ignoriert.

        Returns:
            ``[Closed]``, wenn dadurch eine offene Störung endet, sonst ``[]``.
        """
        reason = EVENT_REASONS.get(event.type)
        if reason is None:
            return []
        actions: list[Action] = []
        if self._open is not None:
            # Ende = letzte Messung vor dem Ereignis; ohne Messung das Ereignis selbst.
            end = self._last_ts if self._last_ts and self._last_ts <= event.ts else event.ts
            actions.append(Closed(end, reason))
        self._open = None
        self._streams.clear()
        self._ignore_before = event.ts + timedelta(seconds=self._settings.settle_seconds)
        return actions

    def _clean(self, m: Measurement, stream: _Stream) -> list[Action]:
        """Unauffällige Runde: Folge abbrechen, Erholung zählen, evtl. schließen."""
        stream.consecutive.clear()
        if stream.clean_streak == 0:
            stream.recovered_ts = m.ts
        stream.clean_streak += 1
        if self._open is None or m.stream not in self._open.involved:
            return []
        needed = self._settings.close_clean_rounds
        involved = [self._streams[key] for key in self._open.involved]
        if any(s.clean_streak < needed for s in involved):
            return []
        end = max(s.recovered_ts for s in involved if s.recovered_ts is not None)
        self._open = None
        # Vorgeschichte löschen, sonst öffnen alte Runden im Zeitfenster gleich wieder.
        self._streams.clear()
        return [Closed(end, EndReason.RESOLVED)]

    def _anomalous(self, m: Measurement, stream: _Stream, found: list[Violation]) -> list[Action]:
        """Auffällige Runde: zählen und prüfen, ob eine Störung beginnt."""
        stream.clean_streak = 0
        stream.recovered_ts = None
        window_start = m.ts - timedelta(seconds=self._settings.open_burst_seconds)
        stream.recent.append(m)
        while stream.recent and stream.recent[0].ts < window_start:
            stream.recent.popleft()

        if self._open is not None:
            self._open.involved.add(m.stream)
            stream.consecutive.clear()  # wird nur zum Öffnen gebraucht
            return []

        stream.consecutive.append(m)
        if len(stream.consecutive) >= self._settings.open_consecutive:
            rule, first = "anhaltend", stream.consecutive[0]
        elif len(stream.recent) >= self._settings.open_burst_count:
            rule, first = "gehaeuft", stream.recent[0]
        else:
            return []

        # Beteiligt sind alle Messreihen, die gerade eine auffällige Vorgeschichte haben.
        involved = {key for key, s in self._streams.items() if s.consecutive or s.recent}
        self._open = _Open(involved=involved)
        trigger = {
            "probe": m.probe,
            "target": m.target,
            "rule": rule,
            "measurement_id": m.id,
            "detected_ts": to_iso(m.ts),
            "violations": [v.as_dict() for v in found],
        }
        return [Opened(first.ts, trigger, m.context_id)]
