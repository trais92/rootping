"""Tests für die Texte von ``rootping status`` und ``rootping analyze``."""

from datetime import timedelta

import pytest

from rootping.analysis import report
from rootping.analysis.engine import Notice
from rootping.analysis.model import Diagnosis, EndReason, Incident, Layer, Source
from tests.factories import T0, at


def incident(**kwargs: object) -> Incident:
    values: dict[str, object] = {
        "id": 3,
        "start_ts": at(0),
        "trigger": {"probe": "ping_internet", "target": "1.1.1.1", "rule": "gehaeuft"},
        "context_id": 1,
    }
    values.update(kwargs)
    return Incident(**values)  # pyright: ignore[reportArgumentType]


@pytest.mark.parametrize(
    ("text", "delta"),
    [("30m", timedelta(minutes=30)), ("24h", timedelta(hours=24)), ("7d", timedelta(days=7)),
     ("1.5h", timedelta(minutes=90)), (" 2H ", timedelta(hours=2))],
)  # fmt: skip
def test_parse_since(text: str, delta: timedelta) -> None:
    assert report.parse_since(text, T0) == T0 - delta


def test_parse_since_all_and_errors() -> None:
    assert report.parse_since("all", T0) is None
    for bad in ("", "h", "gestern", "10", "-5m", "5w"):
        with pytest.raises(ValueError, match="Unverständliche Zeitangabe"):
            report.parse_since(bad, T0)


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(5, "5 s"), (59.6, "1 min 00 s"), (210, "3 min 30 s"), (3900, "1 h 05 min")],
)
def test_duration(seconds: float, text: str) -> None:
    assert report.duration(seconds) == text


def test_notice_texts() -> None:
    opened = report.notice_text(Notice("opened", incident()))
    assert opened.startswith("Störung #3 beginnt ")
    assert "ping_internet → 1.1.1.1 (gehäuft auffällig)" in opened
    closed = incident(end_ts=at(90), end_reason=EndReason.NETWORK_CHANGE)
    assert report.notice_text(Notice("closed", closed)).endswith("(Netzwechsel)")
    d = Diagnosis(3, Source.RULES, Layer.ZIEL, "Nur 9.9.9.9 gestört", "Abwarten", 0.9, [], 1, T0)
    assert report.notice_text(Notice("diagnosed", incident(), d)) == (
        "Störung #3, Regel-Diagnose: ziel – Nur 9.9.9.9 gestört"
    )


def test_incident_line_open_and_closed() -> None:
    line = report.incident_line(incident(), at(125))
    assert "OFFEN seit" in line
    assert "(2 min 05 s)" in line
    done = incident(end_ts=at(200), end_reason=EndReason.RESOLVED)
    assert "(3 min 20 s, wieder unauffällig)" in report.incident_line(done, at(500))


def test_local_time_is_shown() -> None:
    # Gespeichert wird UTC; angezeigt wird die Ortszeit des Rechners.
    assert report.local(T0) == T0.astimezone().strftime("%d.%m. %H:%M:%S")
