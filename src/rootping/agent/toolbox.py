"""Werkzeugkasten des Agenten: Beschreibungen für die API und Ausführung über ``rootping.tools``.

Der Agent sieht nur, was hier steht. Jedes Werkzeug ist eine dünne Hülle um
eine Funktion aus der Lese-Schicht (``rootping.tools``, ADR-014): Eingaben aus
der API prüfen, Funktion aufrufen, Ergebnis als kompaktes JSON zurückgeben.

Zwei Betriebsarten (:class:`Mode`):

- ``evaluation`` (Labor-Auswertung): nur lesende Werkzeuge, **keine**
  Regel-Diagnose und keine Live-Messung. So sieht der Agent dieselben Daten
  wie die Regeln und kann sie nicht abschreiben.
- ``operation`` (``rootping diagnose``): zusätzlich ``get_rule_diagnosis`` und,
  wenn erlaubt, die Live-Werkzeuge ``ping_now`` und ``dns_lookup_now``.

In beiden Arten entfernt der Werkzeugkasten Diagnosen aus allen Störungen,
die er herausgibt. Sonst könnte der Agent über ``list_incidents`` doch die
Regeln oder eigene frühere Antworten lesen.

Ein neues Werkzeug: Funktion in ``rootping.tools``, dann hier Beschreibung in
:meth:`Toolbox.definitions` und Aufruf in :meth:`Toolbox._dispatch`
(``docs/agent.md``, „Werkzeug hinzufügen“).
"""

import asyncio
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel

from rootping import tools
from rootping.analysis.anomaly import ThresholdsSettings
from rootping.probes.base import Probe
from rootping.storage import Storage
from rootping.tools import live
from rootping.tools.models import IncidentOut

PROBES = ["ping_gateway", "ping_internet", "dns_lookup"]
"""Messarten, die der Agent bei ``get_measurements`` als Filter nennen darf."""


class Mode(StrEnum):
    """Betriebsart des Agenten: welche Werkzeuge er bekommt."""

    EVALUATION = "evaluation"
    """Labor-Auswertung: nur lesend, ohne Regel-Diagnose (ADR-014)."""
    OPERATION = "operation"
    """Echter Betrieb: auch Regel-Diagnose und (optional) Live-Messungen."""


class ToolError(Exception):
    """Ein Werkzeugaufruf ist ungültig; die Meldung geht als Fehler an den Agenten zurück."""


@dataclass
class ToolCall:
    """Protokoll eines Werkzeugaufrufs (wird mit der Diagnose gespeichert).

    Attributes:
        name: Name des Werkzeugs.
        input: Eingaben, wie der Agent sie geschickt hat.
        ok: ``False``, wenn das Werkzeug einen Fehler zurückgab.
        result_chars: Länge der Antwort in Zeichen (grobes Maß für die Tokens).
    """

    name: str
    input: dict[str, Any]
    ok: bool
    result_chars: int

    def as_dict(self) -> dict[str, Any]:
        """JSON-taugliche Form für ``diagnoses.details``."""
        return {
            "name": self.name,
            "input": self.input,
            "ok": self.ok,
            "result_chars": self.result_chars,
        }


def _nullable(schema: dict[str, Any]) -> dict[str, Any]:
    """Erlaubt zusätzlich ``null`` (strikte Werkzeuge verlangen alle Felder in ``required``)."""
    kind = schema["type"]
    return {**schema, "type": [kind, "null"]}


def _tool(name: str, description: str, properties: dict[str, Any]) -> dict[str, Any]:
    """Beschreibung eines strikten Werkzeugs: alle Felder Pflicht, keine fremden Felder."""
    return {
        "name": name,
        "description": description,
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    }


TIME = {"type": "string", "description": "ISO 8601 time with timezone, e.g. 2026-12-08T09:15:00Z"}


FLOAT_DIGITS = 2
"""Nachkommastellen in Antworten an den Agenten: 201.89409607920913 wird 201.89 (spart Tokens)."""


def compact(data: Any) -> Any:
    """Rundet alle Kommazahlen in verschachtelten Daten auf :data:`FLOAT_DIGITS` Stellen."""
    if isinstance(data, float):
        return round(data, FLOAT_DIGITS)
    if isinstance(data, dict):
        return {key: compact(value) for key, value in data.items()}
    if isinstance(data, list):
        return [compact(value) for value in data]
    return data


def to_json(data: Any) -> str:
    """Kompaktes JSON für die API: gerundet, ohne Leerzeichen."""
    return json.dumps(compact(data), ensure_ascii=False, separators=(",", ":"))


def _dump(value: BaseModel | Sequence[BaseModel] | None) -> str:
    """Ein oder mehrere Ausgabemodelle der Lese-Schicht als kompaktes JSON."""
    if value is None:
        return to_json(None)
    if isinstance(value, BaseModel):
        return to_json(value.model_dump(mode="json"))
    return to_json([item.model_dump(mode="json") for item in value])


def strip_diagnoses(incident: IncidentOut) -> IncidentOut:
    """Entfernt alle Diagnosen aus einer Störung, bevor der Agent sie sieht."""
    return incident.model_copy(update={"diagnoses": []})


@dataclass
class Toolbox:
    """Die Werkzeuge für eine Diagnose, gebunden an Datenbank, Schwellen und Uhr.

    Attributes:
        storage: Nur lesend geöffnete Datenbank.
        thresholds: Aktuelle Schwellen (für „auffällig“).
        now: Bezugszeitpunkt („jetzt“) für offene Störungen.
        mode: Betriebsart.
        max_rows: Höchstzahl Messrunden pro Aufruf von ``get_measurements``.
        probes: Probes für Live-Werkzeuge; leer = keine Live-Werkzeuge.
        run_async: Führt eine Live-Messung aus (Tests ersetzen das).
        calls: Protokoll aller Aufrufe dieser Diagnose.
        seen_measurement_ids: Messrunden, die der Agent gesehen hat (prüft Belege).
    """

    storage: Storage
    thresholds: ThresholdsSettings
    now: datetime
    mode: Mode
    max_rows: int = 100
    probes: Sequence[Probe[Any]] = ()
    run_async: Callable[[Any], Any] = asyncio.run
    calls: list[ToolCall] = field(default_factory=list[ToolCall])
    seen_measurement_ids: set[int] = field(default_factory=set[int])

    @property
    def live(self) -> bool:
        """Ob die Live-Werkzeuge verfügbar sind (nur im Betrieb und mit Probes)."""
        return self.mode is Mode.OPERATION and bool(self.probes)

    def definitions(self) -> list[dict[str, Any]]:
        """Beschreibungen aller Werkzeuge dieser Betriebsart für den Parameter ``tools``.

        Die Reihenfolge ist fest, damit der Prompt-Cache greift (gleiche
        Werkzeugliste, gleicher Anfang der Anfrage).
        """
        defs = [
            _tool(
                "get_measurements",
                "Individual measurement rounds in a time window, newest first, each with its "
                "assessment against the current thresholds and the violated thresholds. "
                f"At most {self.max_rows} rounds per call; use offset to page and the filters "
                "to narrow down. Ping rounds summarize 10 echoes (avg/max/loss/jitter); "
                "DNS rounds are one query (latency or error).",
                {
                    "start": TIME,
                    "end": TIME,
                    "probe": _nullable({"type": "string", "enum": [*PROBES, None]}),
                    "target": _nullable({"type": "string", "description": "e.g. 1.1.1.1"}),
                    "only_anomalous": {"type": "boolean"},
                    "offset": {"type": "integer", "description": "rounds to skip, 0 first"},
                },
            ),
            _tool(
                "get_stream_stats",
                "Statistics per stream (probe + target) over a time window: rounds, failed, "
                "anomalous, clean share, latency percentiles p50/p95/p99, peak latency, "
                "spikes above max_ms, rounds with loss, mean loss, jitter p95. "
                "Good for comparing streams or periods (e.g. before vs. during).",
                {"start": TIME, "end": TIME},
            ),
            _tool(
                "get_events",
                "Events in a time window: measurement gaps (sleep), network changes "
                "(other network or VPN on/off), service start and stop.",
                {"start": TIME, "end": TIME},
            ),
            _tool(
                "list_incidents",
                "Earlier and later incidents in this database, newest first, without any "
                "diagnoses: start, end, duration, what triggered them. Useful to see "
                "whether a problem repeats.",
                {"limit": {"type": "integer", "description": "1 to 50"}},
            ),
        ]
        if self.mode is Mode.OPERATION:
            defs.append(
                _tool(
                    "get_rule_diagnosis",
                    "The diagnosis of RootPing's fixed decision tree for an incident "
                    "(lowest disturbed layer wins, never more than one cause). A second "
                    "opinion; it can be wrong, especially with combined causes.",
                    {"incident_id": {"type": "integer"}},
                )
            )
        if self.live:
            defs += [
                _tool(
                    "ping_now",
                    "Ping a target NOW (one round of 10 echoes, takes about 10 seconds). "
                    "Measures the present, which may be after the incident ended. "
                    f"Allowed targets: {', '.join(self._live_targets(live.PING_PROBES))}.",
                    {"target": {"type": "string"}},
                ),
                _tool(
                    "dns_lookup_now",
                    "Send one DNS query to a configured DNS server NOW. "
                    f"Allowed servers: {', '.join(self._live_targets((live.DNS_PROBE,)))}.",
                    {"target": {"type": "string"}},
                ),
            ]
        return defs

    def _live_targets(self, names: Sequence[str]) -> list[str]:
        """Erlaubte Ziele eines Live-Werkzeugs (stehen in der Beschreibung für den Agenten)."""
        return sorted(live.allowed_targets(self.probes, names))

    def run(self, name: str, arguments: object) -> tuple[str, bool]:
        """Führt einen Werkzeugaufruf des Agenten aus.

        Args:
            name: Name des Werkzeugs.
            arguments: Eingaben aus dem ``tool_use``-Block.

        Returns:
            Antwort als JSON-Text und ob es ein Fehler war. Fehler werden nicht
            geworfen, sondern dem Agenten gemeldet, damit er es anders versuchen kann.
        """
        args: dict[str, Any] = dict(arguments) if isinstance(arguments, dict) else {}
        try:
            text, ok = self._dispatch(name, args), True
        except (ToolError, ValueError) as err:
            text, ok = json.dumps({"error": str(err)}, ensure_ascii=False), False
        self.calls.append(ToolCall(name, args, ok, len(text)))
        return text, not ok

    def _dispatch(self, name: str, args: dict[str, Any]) -> str:
        """Ruft das passende Werkzeug auf; unbekannte oder gesperrte Werkzeuge sind ein Fehler."""
        allowed = {d["name"] for d in self.definitions()}
        if name not in allowed:
            raise ToolError(f"Unknown or unavailable tool '{name}'.")
        match name:
            case "get_measurements":
                page = tools.get_measurements(
                    self.storage,
                    self.thresholds,
                    _time(args, "start"),
                    _time(args, "end"),
                    probe=args.get("probe") or None,
                    target=args.get("target") or None,
                    only_anomalous=bool(args.get("only_anomalous", False)),
                    limit=self.max_rows,
                    offset=_int(args, "offset", 0),
                )
                self.seen_measurement_ids.update(m.id for m in page.items)
                return _dump(page)
            case "get_stream_stats":
                return _dump(
                    tools.get_stream_stats(
                        self.storage, self.thresholds, _time(args, "start"), _time(args, "end")
                    )
                )
            case "get_events":
                return _dump(
                    tools.get_events(self.storage, _time(args, "start"), _time(args, "end"))
                )
            case "list_incidents":
                limit = min(max(_int(args, "limit", 10), 1), 50)
                page = tools.list_incidents(self.storage, self.now, limit=limit)
                items = [strip_diagnoses(inc) for inc in page.items]
                return _dump(page.model_copy(update={"items": items}))
            case "get_rule_diagnosis":
                return _dump(tools.get_rule_diagnosis(self.storage, _int(args, "incident_id", 0)))
            case "ping_now":
                return _dump(
                    self.run_async(
                        live.ping_now(self.probes, str(args.get("target", "")), self.thresholds)
                    )
                )
            case "dns_lookup_now":
                return _dump(
                    self.run_async(
                        live.dns_lookup_now(
                            self.probes, str(args.get("target", "")), self.thresholds
                        )
                    )
                )
            case _:  # pragma: no cover - durch "allowed" oben ausgeschlossen
                raise ToolError(f"Unknown tool '{name}'.")


def _time(args: dict[str, Any], key: str) -> datetime:
    """Liest einen Zeitpunkt mit Zeitzone aus den Eingaben."""
    value = args.get(key)
    if not isinstance(value, str):
        raise ToolError(f"'{key}' is required (ISO 8601 with timezone).")
    try:
        ts = datetime.fromisoformat(value)
    except ValueError as err:
        raise ToolError(f"'{key}' is not an ISO 8601 time: {value!r}.") from err
    if ts.tzinfo is None:
        raise ToolError(f"'{key}' needs a timezone, e.g. {value}Z.")
    return ts


def _int(args: dict[str, Any], key: str, default: int) -> int:
    """Liest eine ganze Zahl (``null`` = Standardwert)."""
    value = args.get(key)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ToolError(f"'{key}' must be an integer.")
    return value
