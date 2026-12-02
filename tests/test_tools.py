"""Tests der Lese-Schicht ``rootping.tools`` gegen eine simulierte Störung.

Die Datenbank enthält einen Lauf des simulierten Labors (Provider mit 5 %
Verlust) samt Störungserkennung und Regel-Diagnose, genau wie im Messdienst.
"""

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest

from rootping import tools
from rootping.analysis.anomaly import ThresholdsSettings
from rootping.analysis.model import Diagnosis, Layer, Source
from rootping.config import Settings
from rootping.service import build_analyzer, build_probes
from rootping.storage import Storage
from rootping.tools.read import MAX_STATS_DAYS
from tests.labsim import INTERNET, ROUTER, SCENARIOS, T0, LabSimulator

THRESHOLDS = ThresholdsSettings()
TOTAL_S = 120 + 180 + 120
END = T0 + timedelta(seconds=TOTAL_S + 60)


@pytest.fixture(scope="module")
def lab_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Datenbank mit einer erkannten und diagnostizierten Provider-Störung."""
    path = tmp_path_factory.mktemp("tools") / "lab.db"
    scenario = next(s for s in SCENARIOS if s.name == "provider_verlust")
    settings = Settings()
    with Storage.open(path) as storage:
        LabSimulator(scenario, seed=1).run(storage)
        analyzer = build_analyzer(settings, storage, storage, build_probes(settings))
        analyzer.start_at(None)
        analyzer.process_new()
        analyzer.finish()
    return path


@pytest.fixture
def db(lab_db: Path) -> Iterator[Storage]:
    """Die Labor-Datenbank, nur lesend geöffnet (wie in Weboberfläche und Agent)."""
    with Storage.open(lab_db, read_only=True) as storage:
        yield storage


def test_overview_shows_every_stream_and_the_incident(db: Storage) -> None:
    overview = tools.get_overview(db, THRESHOLDS, END, lookback_minutes=60)

    streams = {(s.probe, s.target) for s in overview.streams}
    assert ("ping_gateway", ROUTER) in streams
    assert {("ping_internet", t) for t in INTERNET} <= streams
    assert overview.incidents_total == 1
    assert overview.incidents_open == 0
    assert overview.context is not None
    assert overview.context.gateway == ROUTER
    assert overview.sources == ["rules", "agent"]
    internet = next(s for s in overview.streams if s.probe == "ping_internet")
    assert internet.anomalous > 0
    assert "loss_pct" in internet.reasons


def test_overview_timeline_has_one_symbol_per_round(db: Storage) -> None:
    overview = tools.get_overview(db, THRESHOLDS, END, lookback_minutes=60)

    for s in overview.streams:
        assert len(s.timeline) == s.rounds
        assert set(s.timeline) <= {"c", "a", "u"}
        assert s.timeline.count("a") == s.anomalous
        assert s.timeline.count("u") == s.unknown


def test_overview_without_measurements(storage: Storage) -> None:
    overview = tools.get_overview(storage, THRESHOLDS, END)

    assert overview.last_ts is None
    assert overview.streams == []
    assert overview.measurement_count == 0


def test_series_short_window_has_one_point_per_round(db: Storage) -> None:
    result = tools.get_series(db, THRESHOLDS, T0, T0 + timedelta(minutes=5), max_points=600)

    assert result.bucket_seconds == 10
    gateway = next(s for s in result.series if s.probe == "ping_gateway")
    assert len(gateway.t) == 31  # 0 s bis einschließlich 300 s
    assert all(r == 1 for r in gateway.rounds)
    assert len(gateway.t) == len(gateway.latency_avg) == len(gateway.loss_avg)
    assert result.thresholds["ping_internet"]["latency_ms"] == 60


def test_series_long_window_is_compressed(db: Storage) -> None:
    result = tools.get_series(db, THRESHOLDS, T0, END, max_points=20)

    assert result.bucket_seconds >= (END - T0).total_seconds() / 20
    for series in result.series:
        assert len(series.t) <= 21
    assert len(result.incidents) == 1
    assert {e.type for e in result.events} == {"service_start", "service_stop"}


def test_series_rejects_bad_input(db: Storage) -> None:
    with pytest.raises(ValueError, match="Beginn"):
        tools.get_series(db, THRESHOLDS, END, T0)
    with pytest.raises(ValueError, match="max_points"):
        tools.get_series(db, THRESHOLDS, T0, END, max_points=5)
    with pytest.raises(ValueError, match="Zeitzone"):
        tools.get_series(db, THRESHOLDS, T0.replace(tzinfo=None), END)


def test_measurements_filter_and_paging(db: Storage) -> None:
    page = tools.get_measurements(
        db, THRESHOLDS, T0, END, probe="ping_internet", only_anomalous=True, limit=5
    )

    assert page.total > 5
    assert len(page.items) == 5
    assert all(m.probe == "ping_internet" and m.assessment == "anomalous" for m in page.items)
    assert all(m.violations for m in page.items)
    assert page.items[0].ts >= page.items[-1].ts  # neueste zuerst
    second = tools.get_measurements(
        db, THRESHOLDS, T0, END, probe="ping_internet", only_anomalous=True, limit=5, offset=5
    )
    assert {m.id for m in second.items}.isdisjoint(m.id for m in page.items)


def test_measurements_rejects_bad_page(db: Storage) -> None:
    with pytest.raises(ValueError, match="limit"):
        tools.get_measurements(db, THRESHOLDS, T0, END, limit=0)
    with pytest.raises(ValueError, match="offset"):
        tools.get_measurements(db, THRESHOLDS, T0, END, offset=-1)


def test_incident_list_and_detail(db: Storage) -> None:
    listing = tools.list_incidents(db, END)
    assert listing.total == 1
    [incident] = listing.items
    assert incident.diagnoses[0].source == "rules"
    assert incident.diagnoses[0].layer == Layer.PROVIDER.value

    detail = tools.get_incident(db, incident.id, END, window_before_s=30, window_after_s=60)
    assert detail is not None
    assert detail.window_start == incident.start_ts - timedelta(seconds=30)
    assert incident.end_ts is not None
    assert detail.window_end == incident.end_ts + timedelta(seconds=60)
    assert detail.context is not None
    assert tools.get_incident(db, 999, END) is None


def test_rule_diagnosis_and_unknown_source(db: Storage) -> None:
    rules = tools.get_rule_diagnosis(db, 1)
    assert rules is not None
    assert rules.source == "rules"
    assert any(e.get("measurement_id") for e in rules.evidence)
    assert tools.get_diagnoses(db, 1, "agent") == []
    with pytest.raises(ValueError, match="Quelle"):
        tools.get_diagnoses(db, 1, "orakel")


def test_network_contexts(db: Storage) -> None:
    [context] = tools.list_network_contexts(db)

    assert context.gateway == ROUTER
    assert context.measurements is not None
    assert context.measurements > 0
    assert context.last_ts is not None
    assert tools.get_network_context(db, context.id) == context
    assert tools.get_network_context(db, 999) is None


def test_compare_with_rules_only(db: Storage) -> None:
    comparison = tools.compare_diagnoses(db)

    assert comparison.incidents_total == 1
    assert comparison.diagnosed == {"rules": 1, "agent": 0}
    assert comparison.compared == 0
    assert comparison.counts["rules"]["provider"] == 1
    assert comparison.incidents[0].agree is None


def test_compare_counts_agent_diagnoses_without_code_change(lab_db: Path, tmp_path: Path) -> None:
    copy = tmp_path / "copy.db"
    copy.write_bytes(lab_db.read_bytes())
    with Storage.open(copy) as storage:
        storage.add_diagnosis(
            Diagnosis(
                incident_id=1, source=Source.AGENT, layer=Layer.DNS, cause="Test",
                recommendation="Test", confidence=0.5, evidence=[], duration_ms=10,
                created_ts=END, model="test-model",
            )
        )  # fmt: skip
        comparison = tools.compare_diagnoses(storage)

    assert comparison.diagnosed == {"rules": 1, "agent": 1}
    assert comparison.compared == 1
    assert comparison.agreed == 0
    assert comparison.incidents[0].layers == {"rules": "provider", "agent": "dns"}


def test_models_serialize_to_json(db: Storage) -> None:
    data = tools.get_overview(db, THRESHOLDS, END).model_dump(mode="json")

    assert isinstance(data["now"], str)
    assert data["now"].endswith("Z")


def test_stream_stats_percentiles_and_loss(db: Storage) -> None:
    result = tools.get_stream_stats(db, THRESHOLDS, T0, END)

    assert not result.clipped
    internet = next(s for s in result.streams if s.probe == "ping_internet")
    assert internet.rounds == TOTAL_S // 10
    assert internet.latency_p50 is not None
    assert internet.latency_p95 is not None
    assert internet.latency_p50 <= internet.latency_p95 <= (internet.latency_p99 or 0)
    assert internet.loss_rounds > 0  # 5 % Verlust beim Provider
    assert internet.clean_share is not None
    assert internet.clean_share < 1
    assert internet.peak_ts is not None
    dns = next(s for s in result.streams if s.probe == "dns_lookup")
    assert dns.peak_max is None  # DNS hat keine Einzel-Antworten
    assert dns.spikes == 0


def test_percentile_nearest_rank() -> None:
    from rootping.tools.read import _percentile  # pyright: ignore[reportPrivateUsage]

    values = [float(v) for v in range(1, 101)]
    assert _percentile(values, 0.5) == 50
    assert _percentile(values, 0.95) == 95
    assert _percentile(values, 0.99) == 99
    assert _percentile([7.0], 0.99) == 7
    assert _percentile([], 0.5) is None


def test_long_windows_are_clipped(db: Storage) -> None:
    result = tools.get_stream_stats(db, THRESHOLDS, END - timedelta(days=90), END)

    assert result.clipped
    assert result.start == END - timedelta(days=MAX_STATS_DAYS)


def test_heatmap_counts_by_weekday_and_hour(db: Storage) -> None:
    result = tools.get_heatmap(db, THRESHOLDS, T0, END, probes=["ping_internet"])

    local = T0.astimezone()
    day, hour = local.weekday(), local.hour
    total = sum(sum(row) for row in result.rounds)
    assert total == 2 * (TOTAL_S // 10)  # zwei Internet-Ziele
    assert result.rounds[day][hour] > 0
    assert sum(sum(row) for row in result.anomalous) > 0
    assert len(result.rounds) == 7
    assert all(len(row) == 24 for row in result.rounds)
    with pytest.raises(ValueError, match="Messart"):
        tools.get_heatmap(db, THRESHOLDS, T0, END, probes=[])
