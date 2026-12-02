"""Tests für Stufe 2: Beginn und Ende einer Störung (Zustandsmaschine ohne Datenbank)."""

from rootping.analysis.anomaly import ThresholdsSettings, assess
from rootping.analysis.detector import Closed, IncidentDetector, IncidentSettings, Opened
from rootping.analysis.model import EndReason, Event, Measurement
from tests.factories import at, event, gw, ping

THRESHOLDS = ThresholdsSettings()


def feed(detector: IncidentDetector, *items: Measurement | Event) -> list[Opened | Closed]:
    """Gibt Runden und Ereignisse an den Detektor und sammelt alle Aktionen."""
    actions: list[Opened | Closed] = []
    for item in items:
        if isinstance(item, Event):
            actions += detector.feed_event(item)
        else:
            state, found = assess(item, THRESHOLDS)
            actions += detector.feed(item, state, found)
    return actions


def bad(t: float, target: str = "1.1.1.1") -> Measurement:
    return ping(target, t=t, loss=20)


def good(t: float, target: str = "1.1.1.1") -> Measurement:
    return ping(target, t=t)


def make(**overrides: float) -> IncidentDetector:
    return IncidentDetector(IncidentSettings(settle_seconds=0, **overrides))  # pyright: ignore[reportArgumentType]


def test_three_in_a_row_opens_with_start_at_the_first() -> None:
    d = make()
    actions = feed(d, good(0), bad(10), bad(20))
    assert actions == []
    [opened] = feed(d, bad(30))
    assert isinstance(opened, Opened)
    assert opened.start_ts == at(10)
    assert opened.trigger["rule"] == "anhaltend"
    assert opened.trigger["detected_ts"] == "2026-11-29T12:00:30.000Z"
    assert opened.trigger["violations"] == [{"metric": "loss_pct", "value": 20.0, "threshold": 0}]
    assert opened.context_id == 1


def test_clean_round_breaks_the_sequence() -> None:
    d = make(open_burst_count=99)
    assert feed(d, bad(0), bad(10), good(20), bad(30), bad(40)) == []
    assert len(feed(d, bad(50))) == 1


def test_repeated_short_lags_open_via_burst_rule() -> None:
    # Gaming-Fall: alle 30 s ein Lag, nie 3 hintereinander, aber 4 in 2 Minuten.
    d = make()
    rounds = [bad(t) if t % 30 == 0 else good(t) for t in range(0, 100, 10)]
    actions = feed(d, *rounds)
    [opened] = actions
    assert isinstance(opened, Opened)
    assert opened.trigger["rule"] == "gehaeuft"
    assert opened.start_ts == at(0)


def test_burst_window_forgets_old_rounds() -> None:
    d = make(open_burst_seconds=60, open_consecutive=99)
    # Je eine auffällige Runde alle 30 s: im 60-s-Fenster sind es höchstens 3.
    rounds = [bad(t) if t % 30 == 0 else good(t) for t in range(0, 300, 10)]
    assert feed(d, *rounds) == []


def test_closes_after_six_clean_rounds_with_end_at_recovery() -> None:
    d = make()
    feed(d, bad(0), bad(10), bad(20))
    assert feed(d, *(good(t) for t in range(30, 80, 10))) == []  # 5 saubere Runden
    [closed] = feed(d, good(80))
    assert closed == Closed(at(30), EndReason.RESOLVED)
    assert not d.is_open


def test_one_bad_round_restarts_the_recovery() -> None:
    d = make()
    feed(d, bad(0), bad(10), bad(20), good(30), good(40), bad(50))
    assert feed(d, *(good(t) for t in range(60, 110, 10))) == []
    [closed] = feed(d, good(110))
    assert closed == Closed(at(60), EndReason.RESOLVED)


def test_only_one_incident_and_every_involved_stream_must_recover() -> None:
    d = make()
    actions = feed(
        d,
        bad(0), bad(10), bad(20),             # 1.1.1.1 öffnet
        bad(20, "9.9.9.9"), bad(30, "9.9.9.9"), bad(40, "9.9.9.9"),  # gehört dazu
    )  # fmt: skip
    assert len(actions) == 1
    # 1.1.1.1 erholt sich, 9.9.9.9 noch nicht: Störung bleibt offen.
    assert feed(d, *(good(t) for t in range(30, 100, 10))) == []
    assert d.is_open
    actions = feed(d, *(good(t, "9.9.9.9") for t in range(50, 110, 10)))
    assert actions == [Closed(at(50), EndReason.RESOLVED)]


def test_streams_that_never_were_bad_do_not_block_closing() -> None:
    d = make()
    feed(d, bad(0), bad(10), bad(20), gw(t=5), gw(t=15))
    [closed] = feed(d, *(good(t) for t in range(30, 90, 10)))
    assert isinstance(closed, Closed)


def test_no_immediate_reopen_from_old_history() -> None:
    # Nach dem Schließen ist die Vorgeschichte gelöscht. Sonst würden alte Runden
    # im 2-Minuten-Fenster mit einer einzigen neuen gleich wieder öffnen (Flattern).
    d = make()
    feed(d, bad(0), bad(10), bad(20), *(good(t) for t in range(30, 90, 10)))
    assert not d.is_open
    assert feed(d, bad(90)) == []


def test_gap_closes_at_last_measurement_and_resets() -> None:
    d = make()
    feed(d, bad(0), bad(10), bad(20))
    [closed] = feed(d, event("gap", 600))
    assert closed == Closed(at(20), EndReason.GAP)
    assert feed(d, bad(610), bad(620)) == []  # Zähler zurückgesetzt


def test_network_change_closes_with_its_reason() -> None:
    d = make()
    feed(d, bad(0), bad(10), bad(20))
    assert feed(d, event("network_change", 25)) == [Closed(at(20), EndReason.NETWORK_CHANGE)]


def test_service_start_and_stop_close_as_service_stop() -> None:
    for kind in ("service_start", "service_stop"):
        d = make()
        feed(d, bad(0), bad(10), bad(20))
        assert feed(d, event(kind, 30)) == [Closed(at(20), EndReason.SERVICE_STOP)]


def test_event_without_open_incident_does_nothing() -> None:
    assert feed(make(), event("gap", 0)) == []


def test_unknown_event_type_is_ignored() -> None:
    d = make()
    feed(d, bad(0), bad(10), bad(20))
    assert feed(d, event("etwas_neues", 25)) == []
    assert d.is_open


def test_settle_time_after_start_ignores_first_rounds() -> None:
    d = IncidentDetector(IncidentSettings(settle_seconds=20))
    feed(d, event("service_start", 0))
    # Runden bei 0 und 10 s liegen in der Einschwingzeit und zählen nicht.
    assert feed(d, bad(0), bad(10), bad(20), bad(30)) == []
    assert len(feed(d, bad(40))) == 1


def test_stale_round_from_before_a_reset_is_ignored() -> None:
    # Eine Ping-Runde wird erst ~10 s nach ihrem Beginn gespeichert und kann
    # deshalb nach einem Netzwechsel ankommen, obwohl sie davor begann.
    d = make()
    feed(d, event("network_change", 100))
    assert feed(d, bad(95), bad(96), bad(97)) == []


def test_unknown_rounds_neither_open_nor_close() -> None:
    d = make()
    probe_error = Measurement(99, at(15), "ping_internet", "1.1.1.1", ok=False, error="probe_error")
    actions = feed(d, bad(0), bad(10), probe_error, bad(20))
    assert len(actions) == 1  # die Folge läuft über den Programmfehler hinweg weiter


def test_rounds_out_of_order_across_streams() -> None:
    # DNS (sofort gespeichert) kann vor einer älteren Ping-Runde ankommen.
    d = make()
    actions = feed(d, bad(20, "9.9.9.9"), bad(0), bad(10), bad(20))
    assert len(actions) == 1
    assert isinstance(actions[0], Opened)
    assert actions[0].start_ts == at(0)
