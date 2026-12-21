"""Netz-Logbuch: eine lesbare Textdatei mit allem, was im Netz auffällt.

Die Datenbank ist die eigentliche Quelle aller Messungen. Das Logbuch ist eine
zusätzliche, schlichte Textdatei (``network.log`` im Log-Ordner), die man ohne
RootPing öffnen, durchsuchen oder einem Sprachmodell zum Auswerten geben kann.
Erklärung und Beispiel: ``docs/logbuch.md``.

Was hineinkommt, eine Zeile pro Eintrag:

- ``DIENST``: Start und Ende des Messdiensts, beim Start mit Gerät und Schwellen.
- ``AUFFÄLLIG``: jede Messrunde, die eine Schwelle überschreitet oder fehlschlägt,
  mit allen Messwerten.
- ``STATUS``: alle ``status_minutes`` Minuten eine Zusammenfassung pro Messreihe,
  auch wenn alles gut ist. So sieht man den Normalzustand und erkennt Lücken.
- ``STÖRUNG``: Beginn und Ende einer Störung (Stufe 2 der Erkennung).
- ``DIAGNOSE``: die Regel-Diagnose einer Störung mit Empfehlung.
- ``NETZ`` und ``LÜCKE``: Netzwechsel (anderer Router, VPN) und Messlücken.

Zeiten stehen in Ortszeit mit Zeitzone. Eine Zeile hat immer den Aufbau
``Zeit | ART | Messreihe | Text``. Nur der Messdienst schreibt die Datei
(``rootping run`` und ``rootping start``), damit sie unter Windows gefahrlos
rotiert werden kann (``docs/tech-stack.md`` Abschnitt 3.15).
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from rootping import __version__
from rootping.analysis.anomaly import METRICS, ThresholdsSettings, assess, describe, number
from rootping.analysis.engine import Notice
from rootping.analysis.model import Assessment, Measurement
from rootping.analysis.report import REASON_TEXT, RULE_TEXT, duration, format_values
from rootping.probes.base import ProbeResult
from rootping.timeutil import utc_now

JOURNAL_FILE = "network.log"
"""Dateiname des Logbuchs im Log-Ordner."""

HEADER = """\
# RootPing Netz-Logbuch
# Aufbau jeder Zeile: Zeit (Ortszeit) | ART | Messreihe Ziel | Text
# ART: DIENST, STATUS, AUFFÄLLIG, STÖRUNG, DIAGNOSE, NETZ, LÜCKE
# Messreihen: ping_gateway = Router, ping_internet = Internet, dns_lookup = DNS-Abfragen.
# ø = mittlere Antwortzeit, max = langsamste Antwort, Verlust = Paketverlust,
# Jitter = Schwankung. "a > b" heißt: Wert a liegt über der Schwelle b.
# Eine AUFFÄLLIGE Runde allein ist noch keine Störung; eine STÖRUNG beginnt erst,
# wenn Runden anhaltend oder gehäuft auffallen. Erklärung: docs/logbuch.md
"""
"""Steht am Anfang jeder neuen Datei, damit sie ohne weitere Doku verständlich ist."""

TAG_WIDTH = 9
"""Breite der Spalte ART (längstes Wort: ``AUFFÄLLIG``)."""


class JournalSettings(BaseModel):
    """Abschnitt ``[journal]``: das lesbare Netz-Logbuch (``docs/logbuch.md``).

    Attributes:
        enabled: Ob der Messdienst das Logbuch schreibt.
        file: Pfad der Datei. Leer = ``network.log`` im Log-Ordner des Betriebssystems.
        status_minutes: Alle so vielen Minuten eine STATUS-Zeile pro Messreihe; 0 = nie.
        max_mb: Ab dieser Größe (MB) beginnt eine neue Datei; die alte heißt ``network.log.1``.
        backups: So viele alte Dateien bleiben erhalten.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: bool = True
    file: Path | None = None
    status_minutes: float = Field(default=5, ge=0)
    max_mb: float = Field(default=5, gt=0)
    backups: int = Field(default=5, ge=0)

    def path(self) -> Path:
        """Gibt den tatsächlich verwendeten Pfad der Datei zurück."""
        return self.file or default_journal_path()


def default_journal_path() -> Path:
    r"""Gibt den Standardpfad des Logbuchs zurück.

    Windows: ``%LOCALAPPDATA%\\rootping\\Logs\\network.log``,
    Linux: ``~/.local/state/rootping/log/network.log``.
    """
    # Erst hier importieren: logsetup braucht config, config braucht dieses Modul.
    from rootping import logsetup

    return logsetup.default_log_dir() / JOURNAL_FILE


@dataclass
class _Window:
    """Sammelt die Runden einer Messreihe für die nächste STATUS-Zeile."""

    rounds: int = 0
    anomalous: int = 0
    failed: int = 0
    latencies: list[float] = field(default_factory=list[float])
    maxima: list[float] = field(default_factory=list[float])
    losses: list[float] = field(default_factory=list[float])

    def add(self, m: Measurement, assessment: Assessment) -> None:
        """Zählt eine Runde mit."""
        self.rounds += 1
        self.anomalous += assessment is Assessment.ANOMALOUS
        self.failed += not m.ok
        if m.latency_ms is not None:
            self.latencies.append(m.latency_ms)
        if m.max_ms is not None or m.latency_ms is not None:
            self.maxima.append(m.max_ms if m.max_ms is not None else m.latency_ms or 0.0)
        if m.loss_pct is not None:
            self.losses.append(m.loss_pct)

    def text(self) -> str:
        """Zusammenfassung, z. B. ``ø 18 ms, max 41 ms, Verlust 0 %, 0/30 auffällig``."""
        parts: list[str] = []
        if self.latencies:
            parts.append(f"ø {number(sum(self.latencies) / len(self.latencies))} ms")
        if self.maxima:
            parts.append(f"max {number(max(self.maxima))} ms")
        if self.losses:
            parts.append(f"Verlust {number(sum(self.losses) / len(self.losses))} %")
        if self.failed:
            parts.append(f"{self.failed} fehlgeschlagen")
        parts.append(f"{self.anomalous}/{self.rounds} auffällig")
        return ", ".join(parts)


class Journal:
    """Schreibt das Netz-Logbuch. Wird vom Messdienst (``service.run_service``) gefüttert.

    Die Methoden passen direkt zu den Aufrufen, die der Messdienst ohnehin hat:
    :meth:`results` zu ``on_results``, :meth:`notice` zu ``on_notice`` und
    :meth:`event` zu ``on_event`` des Schedulers. Ein Fehler beim Schreiben
    stoppt nie die Messung (``logging`` meldet ihn nur auf stderr).
    """

    def __init__(self, settings: JournalSettings, thresholds: ThresholdsSettings) -> None:
        """Öffnet die Datei (legt Ordner und Kopfzeilen bei Bedarf an).

        Args:
            settings: Abschnitt ``[journal]``.
            thresholds: Schwellen, nach denen Runden als auffällig gelten.
        """
        self.path = settings.path()
        self._settings = settings
        self._thresholds = thresholds
        self._windows: dict[tuple[str, str], _Window] = {}
        self._window_start: datetime | None = None

        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handler = _HeaderedFileHandler(
            self.path,
            maxBytes=int(settings.max_mb * 1_000_000),
            backupCount=settings.backups,
        )
        self._handler.setFormatter(logging.Formatter("%(message)s"))
        # Eigener, nicht registrierter Logger: Die Zeilen landen nur hier,
        # nicht in der Konsole oder in run.log.
        self._logger = logging.Logger("rootping.journal")
        self._logger.addHandler(self._handler)

    def close(self) -> None:
        """Schreibt die letzte STATUS-Zeile und schließt die Datei."""
        self._flush_status(utc_now())
        self._handler.close()

    # --- Eingänge vom Messdienst ---------------------------------------------

    def start(self, place: str | None = None) -> None:
        """Schreibt die DIENST-Zeile beim Start, mit Gerät und den gültigen Schwellen.

        Args:
            place: Optionale Beschreibung von Gerät und Netz.
        """
        now = utc_now()
        where = f", {place}" if place else ""
        self._write(now, "DIENST", "-", f"Messdienst gestartet (RootPing {__version__}{where})")
        self._write(now, "DIENST", "-", f"Schwellen: {self._threshold_text()}")

    def stop(self) -> None:
        """Schreibt die letzte STATUS-Zeile und die DIENST-Zeile beim Beenden."""
        now = utc_now()
        self._flush_status(now)
        self._write(now, "DIENST", "-", "Messdienst beendet")

    def results(self, results: Sequence[ProbeResult]) -> None:
        """Nimmt eine gespeicherte Runde entgegen: auffällige Runden sofort, sonst nur zählen."""
        for result in results:
            m = _measurement(result)
            assessment, found = assess(m, self._thresholds)
            self._windows.setdefault((m.probe, m.target), _Window()).add(m, assessment)
            if assessment is Assessment.ANOMALOUS:
                reasons = ", ".join(describe(v) for v in found)
                text = f"{reasons} | Werte: {format_values(m)}"
                self._write(m.ts, "AUFFÄLLIG", f"{m.probe} {m.target}", text)
        self._maybe_status(utc_now())

    def notice(self, notice: Notice) -> None:
        """Schreibt Beginn und Ende einer Störung und ihre Regel-Diagnose."""
        inc = notice.incident
        if notice.kind == "opened":
            t = inc.trigger
            rule = RULE_TEXT.get(str(t.get("rule")), str(t.get("rule")))
            self._write(
                inc.start_ts,
                "STÖRUNG",
                f"{t.get('probe')} {t.get('target')}",
                f"Störung #{inc.id} beginnt ({rule})",
            )
        elif notice.kind == "closed":
            reason = REASON_TEXT[inc.end_reason] if inc.end_reason else "?"
            end = inc.end_ts or utc_now()
            lasted = duration((end - inc.start_ts).total_seconds())
            self._write(end, "STÖRUNG", "-", f"Störung #{inc.id} endet nach {lasted} ({reason})")
        elif notice.diagnosis is not None:
            d = notice.diagnosis
            sure = f", Sicherheit {d.confidence:.2f}" if d.confidence is not None else ""
            text = f"Störung #{inc.id}, Regel-Diagnose: Ebene {d.layer}{sure} – {d.cause}"
            self._write(d.created_ts, "DIAGNOSE", "-", text)
            advice = f"Störung #{inc.id}, Empfehlung: {d.recommendation}"
            self._write(d.created_ts, "DIAGNOSE", "-", advice)

    def event(self, kind: str, data: dict[str, Any] | None = None) -> None:
        """Schreibt Netzwechsel und Messlücken (Ereignisse des Schedulers).

        Args:
            kind: Ereignistyp aus ``storage.EventType`` (``gap``, ``network_change`` …).
            data: Zusatzangaben des Ereignisses.
        """
        now = utc_now()
        data = data or {}
        if kind == "gap":
            gap = duration(float(data.get("gap_seconds", 0)))
            self._write(now, "LÜCKE", "-", f"keine Messungen für {gap} (Ruhezustand?)")
        elif kind == "network_change":
            old, new = _network(data.get("from")), _network(data.get("to"))
            self._write(now, "NETZ", "-", f"Netzwechsel: {old} → {new}")

    # --- intern ----------------------------------------------------------------

    def _maybe_status(self, now: datetime) -> None:
        """Schreibt die STATUS-Zeilen, sobald ``status_minutes`` vorbei sind."""
        minutes = self._settings.status_minutes
        if minutes <= 0:
            self._windows.clear()
            return
        if self._window_start is None:
            self._window_start = now
        elif now - self._window_start >= timedelta(minutes=minutes):
            self._flush_status(now)

    def _flush_status(self, now: datetime) -> None:
        """Schreibt eine STATUS-Zeile pro Messreihe und beginnt ein neues Zeitfenster."""
        if self._windows and self._window_start is not None:
            span = duration((now - self._window_start).total_seconds())
            for (probe, target), window in sorted(self._windows.items()):
                self._write(now, "STATUS", f"{probe} {target}", f"letzte {span}: {window.text()}")
        self._windows.clear()
        self._window_start = now

    def _write(self, ts: datetime, tag: str, stream: str, text: str) -> None:
        """Schreibt eine Zeile ``Zeit | ART | Messreihe | Text``."""
        when = ts.astimezone().isoformat(sep=" ", timespec="seconds")
        self._logger.info("%s | %-*s | %s | %s", when, TAG_WIDTH, tag, stream, text)

    def _threshold_text(self) -> str:
        """Alle Schwellen kurz, z. B. ``ping_internet ø>60 max>100 Verlust>0 Jitter>10``."""
        labels = {"latency_ms": "ø", "max_ms": "max", "loss_pct": "Verlust", "jitter_ms": "Jitter"}
        parts: list[str] = []
        for probe in type(self._thresholds).model_fields:
            limits = self._thresholds.for_probe(probe)
            if limits is None:
                continue
            values = [
                f"{labels[metric]}>{number(float(limit))}"
                for metric in METRICS
                if (limit := getattr(limits, metric)) is not None
            ]
            parts.append(f"{probe} {' '.join(values)}")
        return "; ".join(parts) + " (ms bzw. %)"


class _HeaderedFileHandler(RotatingFileHandler):
    """Rotierende Datei, die in jeder neuen Datei mit den Kopfzeilen (:data:`HEADER`) beginnt."""

    def __init__(self, path: Path, *, maxBytes: int, backupCount: int) -> None:  # noqa: N803
        """Öffnet die Datei und schreibt die Kopfzeilen, wenn sie neu oder leer ist."""
        super().__init__(path, maxBytes=maxBytes, backupCount=backupCount, encoding="utf-8")
        self._write_header_if_empty()

    def doRollover(self) -> None:  # noqa: N802 (Name aus logging)
        """Beginnt eine neue Datei und schreibt die Kopfzeilen hinein."""
        super().doRollover()
        self._write_header_if_empty()

    def _write_header_if_empty(self) -> None:
        if self.stream is not None and self.stream.tell() == 0:
            self.stream.write(HEADER)
            self.stream.flush()


def _measurement(result: ProbeResult) -> Measurement:
    """Wandelt ein Ergebnis der Probe in eine Messung für die Bewertung um (ohne ID)."""
    return Measurement(
        id=0,
        ts=result.ts,
        probe=result.probe,
        target=result.target,
        ok=result.ok,
        latency_ms=result.latency_ms,
        loss_pct=result.loss_pct,
        jitter_ms=result.jitter_ms,
        max_ms=result.max_ms,
        error=result.error,
    )


def _network(value: object) -> str:
    """Beschreibt einen Netzwerk-Kontext aus einem Ereignis, z. B. ``Router 192.168.1.1 (eth0)``."""
    if not isinstance(value, dict):
        return "kein Netz"
    gateway = value.get("gateway") or "?"
    interface = value.get("interface") or "?"
    vpn = f", VPN {value['vpn']}" if value.get("vpn") else ""
    return f"Router {gateway} ({interface}{vpn})"
