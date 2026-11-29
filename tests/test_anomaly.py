"""Tests für Stufe 1: Ist eine Messrunde auffällig?"""

import pytest

from rootping.analysis.anomaly import (
    MetricThresholds,
    ThresholdsSettings,
    assess,
    describe,
    number,
    violations,
)
from rootping.analysis.model import Assessment, Measurement, Violation
from tests.factories import at, dns, gw, ping

DEFAULT = ThresholdsSettings()


def test_clean_internet_round_is_not_anomalous() -> None:
    assert assess(ping(avg=20, max_ms=40, jitter=3), DEFAULT) == (Assessment.CLEAN, [])


@pytest.mark.parametrize(
    ("measurement", "metric"),
    [
        (ping(avg=61), "latency_ms"),
        (ping(avg=20, max_ms=101), "max_ms"),
        (ping(loss=10), "loss_pct"),
        (ping(jitter=10.5), "jitter_ms"),
        (gw(avg=11), "latency_ms"),
        (dns(latency=101), "latency_ms"),
    ],
)
def test_each_threshold_is_checked(measurement: Measurement, metric: str) -> None:
    state, found = assess(measurement, DEFAULT)
    assert state is Assessment.ANOMALOUS
    assert [v.metric for v in found] == [metric]


def test_value_equal_to_threshold_is_still_clean() -> None:
    # „Größer als“ die Schwelle zählt, nicht „gleich“: 60 ms sind noch gut, 60.1 nicht.
    assert assess(ping(avg=60, max_ms=60), DEFAULT)[0] is Assessment.CLEAN
    assert assess(ping(avg=60.1, max_ms=61), DEFAULT)[0] is Assessment.ANOMALOUS


def test_gaming_case_60_ms_internet_but_10_ms_router() -> None:
    # Router und Internet haben getrennte Schwellen (docs/diagnose.md, Stufe 1).
    assert assess(gw(avg=12), DEFAULT)[0] is Assessment.ANOMALOUS
    assert assess(ping(avg=12), DEFAULT)[0] is Assessment.CLEAN


def test_any_loss_counts() -> None:
    [v] = violations(ping(loss=10), DEFAULT)
    assert v == Violation("loss_pct", 10, 0)


def test_no_reply_is_an_error_and_full_loss() -> None:
    found = violations(ping(error="no_reply"), DEFAULT)
    assert [v.metric for v in found] == ["error", "loss_pct"]
    assert found[0].value == "no_reply"


def test_dns_error_is_anomalous() -> None:
    state, found = assess(dns(error="timeout"), DEFAULT)
    assert state is Assessment.ANOMALOUS
    assert found == [Violation("error", "timeout")]


def test_probe_error_is_unknown_not_anomalous() -> None:
    # Ein Programmfehler ist keine Netzstörung: weder auffällig noch unauffällig.
    m = Measurement(1, at(0), "ping_internet", "1.1.1.1", ok=False, error="probe_error")
    assert assess(m, DEFAULT) == (Assessment.UNKNOWN, [])


def test_blocked_dns_name_is_judged_by_its_latency() -> None:
    # Pi-hole blockt den Testnamen: Antwort kam, also zählt nur die Antwortzeit.
    assert assess(dns(error="blocked", latency=8), DEFAULT)[0] is Assessment.CLEAN
    assert assess(dns(error="blocked", latency=300), DEFAULT)[0] is Assessment.ANOMALOUS


def test_ignore_list_is_configurable() -> None:
    strict = ThresholdsSettings(ignore_errors=[])
    assert assess(dns(error="blocked", latency=8), strict)[0] is Assessment.ANOMALOUS


def test_missing_threshold_is_not_checked() -> None:
    lenient = ThresholdsSettings.model_validate(
        {"ping_internet": {"latency_ms": None, "max_ms": None, "jitter_ms": None}}
    )
    assert assess(ping(avg=500, max_ms=900, jitter=80), lenient)[0] is Assessment.CLEAN


def test_unknown_probe_counts_only_errors() -> None:
    m = Measurement(1, at(0), "neue_probe", "x", ok=True, latency_ms=9999)
    assert assess(m, DEFAULT)[0] is Assessment.CLEAN
    failed = Measurement(2, at(0), "neue_probe", "x", ok=False, error="timeout")
    assert assess(failed, DEFAULT)[0] is Assessment.ANOMALOUS


def test_failed_round_without_error_code_still_counts() -> None:
    m = Measurement(1, at(0), "ping_internet", "1.1.1.1", ok=False)
    assert violations(m, DEFAULT) == [Violation("error", "unknown")]


def test_describe_is_short_and_readable() -> None:
    assert describe(Violation("loss_pct", 20.0, 0)) == "Verlust 20 % > 0 %"
    assert describe(Violation("max_ms", 219.991, 100)) == "max 220 ms > 100 ms"
    assert describe(Violation("latency_ms", 61.25, 60)) == "ø 61.2 ms > 60 ms"
    assert describe(Violation("error", "timeout")) == "Fehler timeout"


def test_number_format() -> None:
    assert number(12.0) == "12"
    assert number(0.25) == "0.2"  # Rundung nach Python: auf gerade Ziffer
    assert number(3.14159) == "3.1"


def test_thresholds_reject_nonsense() -> None:
    with pytest.raises(ValueError, match="loss_pct"):
        MetricThresholds(loss_pct=150)
    with pytest.raises(ValueError, match="latency_ms"):
        MetricThresholds(latency_ms=-1)
