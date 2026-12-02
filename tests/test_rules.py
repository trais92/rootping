"""Tests für die Regel-Baseline (Entscheidungsbaum) mit handgebauten Messreihen."""

from collections.abc import Callable

from rootping.analysis.anomaly import ThresholdsSettings
from rootping.analysis.model import Layer, Measurement
from rootping.analysis.rules import (
    RECOMMENDATIONS,
    VPN_RECOMMENDATION,
    RulesSettings,
    diagnose,
    diagnosis_window,
    summarize_streams,
)
from tests.factories import ROUTER, at, dns, gw, ping

THRESHOLDS = ThresholdsSettings()
RULES = RulesSettings()
DETECTED = at(60)


def series(
    make: Callable[[float], Measurement], every: float = 10, until: float = 120
) -> list[Measurement]:
    """Eine Messreihe von 0 bis ``until`` Sekunden."""
    return [make(t) for t in range(0, int(until), int(every))]


def healthy(
    *, gateway: bool = True, internet: bool = True, dns_ok: bool = True
) -> list[Measurement]:
    """Unauffällige Messreihen für die Schichten, die nicht ersetzt werden."""
    rows: list[Measurement] = []
    if gateway:
        rows += series(lambda t: gw(t=t))
    if internet:
        rows += series(lambda t: ping("1.1.1.1", t=t)) + series(lambda t: ping("9.9.9.9", t=t))
    if dns_ok:
        rows += series(lambda t: dns(ROUTER, t=t), every=30)
        rows += series(lambda t: dns("1.1.1.1", t=t), every=30)
    return rows


def run(rows: list[Measurement], **kwargs: object) -> object:
    return diagnose(rows, THRESHOLDS, RULES, detected_ts=DETECTED, gateway=ROUTER, **kwargs)  # pyright: ignore[reportArgumentType]


def test_router_problem_wins_even_if_everything_else_is_bad() -> None:
    rows = series(lambda t: gw(t=t, loss=30))
    rows += series(lambda t: ping("1.1.1.1", t=t, loss=30))
    rows += series(lambda t: ping("9.9.9.9", t=t, loss=30))
    rows += series(lambda t: dns(ROUTER, t=t, error="timeout"), every=30)
    result = diagnose(rows, THRESHOLDS, RULES, detected_ts=DETECTED, gateway=ROUTER)
    assert result.layer is Layer.HEIMNETZ
    assert "router" in result.cause
    assert result.recommendation == RECOMMENDATIONS[Layer.HEIMNETZ]
    assert result.confidence == 1.0


def test_single_router_blip_does_not_win() -> None:
    # 1 von 12 Router-Runden auffällig (8 %) bleibt unter layer_share = 25 %.
    rows = [gw(t=t, loss=10 if t == 50 else 0) for t in range(0, 120, 10)]
    rows += series(lambda t: ping("1.1.1.1", t=t, loss=20))
    rows += series(lambda t: ping("9.9.9.9", t=t, loss=20))
    result = diagnose(rows, THRESHOLDS, RULES, detected_ts=DETECTED, gateway=ROUTER)
    assert result.layer is Layer.PROVIDER


def test_all_internet_targets_bad_means_provider() -> None:
    rows = healthy(internet=False)
    rows += series(lambda t: ping("1.1.1.1", t=t, avg=90))
    rows += series(lambda t: ping("9.9.9.9", t=t, avg=95))
    result = diagnose(rows, THRESHOLDS, RULES, detected_ts=DETECTED, gateway=ROUTER)
    assert result.layer is Layer.PROVIDER
    assert result.cause.startswith("All internet targets are disturbed")
    assert "at your internet line or provider" in result.cause


def test_provider_with_vpn_names_the_vpn() -> None:
    rows = healthy(internet=False)
    rows += series(lambda t: ping("1.1.1.1", t=t, loss=50))
    rows += series(lambda t: ping("9.9.9.9", t=t, loss=50))
    result = diagnose(rows, THRESHOLDS, RULES, detected_ts=DETECTED, gateway=ROUTER, vpn="wg0")
    assert result.layer is Layer.PROVIDER
    assert "VPN (wg0)" in result.cause
    assert result.recommendation == VPN_RECOMMENDATION


def test_one_target_bad_others_clean_means_ziel() -> None:
    rows = healthy(internet=False)
    rows += series(lambda t: ping("1.1.1.1", t=t))
    rows += series(lambda t: ping("9.9.9.9", t=t, loss=30))
    result = diagnose(rows, THRESHOLDS, RULES, detected_ts=DETECTED, gateway=ROUTER)
    assert result.layer is Layer.ZIEL
    assert result.cause.startswith("Only 9.9.9.9 is disturbed")


def test_other_target_partly_affected_means_provider_not_ziel() -> None:
    # 9.9.9.9 klar gestört, 1.1.1.1 in 2 von 12 Runden (17 %): mitbetroffen, nicht sauber.
    rows = healthy(internet=False)
    rows += [ping("1.1.1.1", t=t, loss=10 if t in (20, 70) else 0) for t in range(0, 120, 10)]
    rows += series(lambda t: ping("9.9.9.9", t=t, loss=30))
    result = diagnose(rows, THRESHOLDS, RULES, detected_ts=DETECTED, gateway=ROUTER)
    assert result.layer is Layer.PROVIDER
    assert "affected too" in result.cause


def test_single_internet_target_bad_is_provider() -> None:
    rows = healthy(internet=False) + series(lambda t: ping("1.1.1.1", t=t, loss=30))
    assert run(rows).layer is Layer.PROVIDER  # pyright: ignore[reportAttributeAccessIssue]


def test_only_router_dns_bad() -> None:
    rows = healthy(dns_ok=False)
    rows += series(lambda t: dns(ROUTER, t=t, latency=400), every=30)
    rows += series(lambda t: dns("1.1.1.1", t=t), every=30)
    result = diagnose(rows, THRESHOLDS, RULES, detected_ts=DETECTED, gateway=ROUTER)
    assert result.layer is Layer.DNS
    assert result.cause.startswith("The router's DNS is")


def test_all_dns_servers_bad() -> None:
    rows = healthy(dns_ok=False)
    rows += series(lambda t: dns(ROUTER, t=t, error="timeout"), every=30)
    rows += series(lambda t: dns("1.1.1.1", t=t, error="servfail"), every=30)
    result = diagnose(rows, THRESHOLDS, RULES, detected_ts=DETECTED, gateway=ROUTER)
    assert result.layer is Layer.DNS
    assert result.cause.startswith("All DNS servers are")
    assert any("error timeout ×4" in e["note"] for e in result.evidence)


def test_single_public_dns_bad() -> None:
    rows = healthy(dns_ok=False)
    rows += series(lambda t: dns(ROUTER, t=t), every=30)
    rows += series(lambda t: dns("1.1.1.1", t=t, error="timeout"), every=30)
    assert run(rows).cause.startswith("One DNS server is")  # pyright: ignore[reportAttributeAccessIssue]


def test_short_blip_already_over_is_keine_stoerung() -> None:
    rows = healthy(internet=False)
    rows += [ping("1.1.1.1", t=t, loss=10 if t in (30, 60) else 0) for t in range(0, 120, 10)]
    rows += series(lambda t: ping("9.9.9.9", t=t))
    result = diagnose(rows, THRESHOLDS, RULES, detected_ts=at(60), gateway=ROUTER)
    assert result.layer is Layer.KEINE_STOERUNG
    assert result.confidence is None


def test_scattered_anomalies_that_continue_are_unklar() -> None:
    rows = healthy(internet=False)
    rows += [ping("1.1.1.1", t=t, loss=10 if t in (30, 90) else 0) for t in range(0, 120, 10)]
    rows += [ping("9.9.9.9", t=t, loss=10 if t == 100 else 0) for t in range(0, 120, 10)]
    result = diagnose(rows, THRESHOLDS, RULES, detected_ts=at(60), gateway=ROUTER)
    assert result.layer is Layer.UNKLAR
    assert result.recommendation == RECOMMENDATIONS[Layer.UNKLAR]


def test_rules_never_name_a_second_cause() -> None:
    # Szenario „kombiniert“: Die Regeln melden nur die unterste Schicht (gewollte Schwäche).
    rows = healthy(internet=False, dns_ok=False)
    rows += series(lambda t: ping("1.1.1.1", t=t, loss=10))
    rows += series(lambda t: ping("9.9.9.9", t=t, loss=10))
    rows += series(lambda t: dns(ROUTER, t=t, latency=300), every=30)
    rows += series(lambda t: dns("1.1.1.1", t=t, latency=300), every=30)
    result = diagnose(rows, THRESHOLDS, RULES, detected_ts=DETECTED, gateway=ROUTER)
    assert result.layer is Layer.PROVIDER
    assert "DNS" not in result.cause


def test_evidence_lists_every_stream_and_the_worst_rounds() -> None:
    rows = healthy(internet=False)
    rows += series(lambda t: ping("1.1.1.1", t=t, loss=t / 2))  # Verlust wächst
    rows += series(lambda t: ping("9.9.9.9", t=t, loss=10))
    result = diagnose(rows, THRESHOLDS, RULES, detected_ts=DETECTED, gateway=ROUTER)
    overview = [e for e in result.evidence if e["measurement_id"] is None]
    single = [e for e in result.evidence if e["measurement_id"] is not None]
    assert len(overview) == 5  # Router, 2 Internet-Ziele, 2 DNS-Server
    assert len(single) == RULES.max_evidence
    assert "loss 55 %" in single[0]["note"]  # die schlimmste Runde zuerst


def test_unknown_rounds_are_left_out() -> None:
    rows = [
        Measurement(t, at(t), "ping_internet", "1.1.1.1", ok=False, error="probe_error")
        for t in range(10, 60, 10)
    ]
    rows.append(ping("1.1.1.1", t=0))
    summary = summarize_streams(rows, THRESHOLDS)[("ping_internet", "1.1.1.1")]
    assert summary.rounds == 1


def test_probe_without_layer_is_ignored() -> None:
    other = Measurement(1, at(10), "neue_probe", "x", ok=False, error="timeout")
    rows = [*healthy(), other]
    assert run(rows).layer in (Layer.KEINE_STOERUNG, Layer.UNKLAR)  # pyright: ignore[reportAttributeAccessIssue]


def test_window_spans_before_start_to_after_detection() -> None:
    start, end = diagnosis_window(at(100), at(130), RULES)
    assert start == at(70)
    assert end == at(190)
