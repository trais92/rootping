"""Tests für die Kommandozeile mit gefälschtem Netzwerk."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

import rootping.net.dns_query
import rootping.net.resolve
import rootping.platform
from rootping import cli, logsetup
from rootping.platform import NetworkContext
from rootping.probes import ping
from rootping.storage import Storage

runner = CliRunner()


@pytest.fixture
def fake_network(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Ersetzt alle Netzwerk- und Betriebssystem-Aufrufe durch Fälschungen."""

    async def echo(target: str, timeout: float) -> float | None:
        return 5.0

    monkeypatch.setattr(rootping.platform, "echo", echo)
    monkeypatch.setattr(
        rootping.platform,
        "current_network",
        lambda: NetworkContext("192.168.1.1", "eth0", host="TESTPC", local_ip="192.168.1.20"),
    )
    monkeypatch.setattr(rootping.platform, "ping_permission_problem", lambda: None)

    async def dns_query(server: str, name: str, timeout: float, port: int = 53) -> float:
        return 7.0

    monkeypatch.setattr(rootping.net.dns_query, "query", dns_query)
    monkeypatch.setattr(rootping.net.dns_query, "system_nameserver", lambda: "192.168.1.1")
    monkeypatch.setattr(ping, "ECHO_PERIOD_S", 0.01)
    monkeypatch.setattr(logsetup, "default_log_dir", lambda: tmp_path / "logs")
    monkeypatch.setattr("rootping.config.default_config_path", lambda: tmp_path / "fehlt.toml")


def write_config(tmp_path: Path) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(
        f'database = "{(tmp_path / "r.db").as_posix()}"\n'
        "[probes.ping_gateway]\ninterval = 2\n"
        '[probes.ping_internet]\ninterval = 2\ntargets = ["1.1.1.1"]\n'
        "[probes.dns_lookup]\ninterval = 2\n",
        encoding="utf-8",
    )
    return path


@pytest.mark.usefixtures("fake_network", "restore_logging")
def test_run_measures_and_stores(tmp_path: Path) -> None:
    result = runner.invoke(
        cli.app, ["run", "--config", str(write_config(tmp_path)), "--rounds", "1"]
    )
    assert result.exit_code == 0, result.output
    assert "ping_gateway" in result.output
    assert "192.168.1.1" in result.output
    with Storage.open(tmp_path / "r.db") as db:
        rows = db.recent_measurements()
    assert {(r["probe"], r["target"]) for r in rows} == {
        ("ping_gateway", "192.168.1.1"),
        ("ping_internet", "1.1.1.1"),
        ("dns_lookup", "192.168.1.1"),  # gateway und system sind hier dieselbe Adresse
        ("dns_lookup", "1.1.1.1"),
    }
    pings = [r for r in rows if r["probe"].startswith("ping")]
    assert all(r["latency_ms"] == 5.0 and r["loss_pct"] == 0.0 for r in pings)
    assert all(r["latency_ms"] == 7.0 for r in rows if r["probe"] == "dns_lookup")


@pytest.mark.usefixtures("fake_network", "restore_logging")
def test_run_writes_the_journal_and_log_shows_it(tmp_path: Path) -> None:
    config = str(write_config(tmp_path))
    empty = runner.invoke(cli.app, ["log", "--config", config])
    assert empty.exit_code == 0, empty.output
    assert "Noch keine Einträge" in empty.output

    runner.invoke(cli.app, ["run", "--config", config, "--rounds", "1"])
    journal = tmp_path / "logs" / "network.log"
    assert journal.is_file()
    result = runner.invoke(cli.app, ["log", "--config", config, "-n", "5"])
    assert result.exit_code == 0, result.output
    assert str(journal) in result.output
    assert "Messdienst beendet" in result.output


@pytest.mark.usefixtures("fake_network", "restore_logging")
def test_run_stops_with_clear_message_without_ping_rights(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rootping.platform, "ping_permission_problem", lambda: "Bitte freigeben")
    result = runner.invoke(cli.app, ["run", "--config", str(write_config(tmp_path))])
    assert result.exit_code == 3
    assert "Bitte freigeben" in result.output


@pytest.mark.usefixtures("fake_network")
def test_check_reports_router_and_test_pings(tmp_path: Path) -> None:
    result = runner.invoke(cli.app, ["check", "--config", str(write_config(tmp_path))])
    assert result.exit_code == 0, result.output
    assert "Ping-Rechte:   OK" in result.output
    assert "192.168.1.1 über eth0" in result.output
    assert "Gerät:         TESTPC, eigene IP 192.168.1.20" in result.output
    assert "5.0 ms, 5.0 ms, 5.0 ms" in result.output
    assert "Test-DNS" in result.output
    assert "7.0 ms" in result.output


@pytest.mark.usefixtures("fake_network")
def test_check_explains_vpn_and_blocked_test_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vpn = NetworkContext("192.168.1.1", "Ethernet 2", vpn="wg0", dns_servers=("10.5.0.2",))
    monkeypatch.setattr(rootping.platform, "current_network", lambda: vpn)

    async def blocked(server: str, name: str, timeout: float, port: int = 53) -> float:
        raise rootping.net.dns_query.DnsQueryError("blocked", 3.0)

    monkeypatch.setattr(rootping.net.dns_query, "query", blocked)
    result = runner.invoke(cli.app, ["check", "--config", str(write_config(tmp_path))])
    assert result.exit_code == 0, result.output
    assert "VPN:           aktiv über wg0" in result.output
    assert "DNS-Server:    10.5.0.2" in result.output
    assert "10.5.0.2" in result.output.split("Test-DNS")[1]
    assert "WARNUNG" in result.output


@pytest.mark.usefixtures("fake_network")
def test_check_resolves_hostname_targets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def resolver(name: str, timeout: float) -> str:
        return "203.0.113.7"

    monkeypatch.setattr(rootping.net.resolve, "resolve_ipv4", resolver)
    config = tmp_path / "host.toml"
    config.write_text(
        '[probes.ping_internet]\ntargets = ["www.ea.com"]\nallow_hostnames = true\n',
        encoding="utf-8",
    )
    result = runner.invoke(cli.app, ["check", "--config", str(config)])
    assert result.exit_code == 0, result.output
    assert "www.ea.com = 203.0.113.7" in result.output


@pytest.mark.usefixtures("fake_network")
def test_invalid_config_gives_exit_code_2(tmp_path: Path) -> None:
    bad = tmp_path / "bad.toml"
    bad.write_text("[probes.ping_internet]\ntimeout = -1\n", encoding="utf-8")
    result = runner.invoke(cli.app, ["check", "--config", str(bad)])
    assert result.exit_code == 2
    assert "probes.ping_internet.timeout" in result.output


def test_console_line_shows_only_values_the_probe_has() -> None:
    from rootping.probes.base import ProbeResult
    from rootping.timeutil import utc_now

    dns_line = cli._format_result(ProbeResult("dns_lookup", "1.1.1.1", utc_now(), True, 11.0))
    assert "11.0 ms" in dns_line
    assert "Verlust" not in dns_line
    ping_line = cli._format_result(
        ProbeResult("ping_internet", "1.1.1.1", utc_now(), True, 14.1, 10.0, 3.2, 31.0)
    )
    assert "Verlust  10.0 %" in ping_line


# --- Sprint 2: status und analyze ----------------------------------------------


def outage_db(tmp_path: Path) -> Path:
    """Konfiguration mit einer Datenbank, die einen simulierten Provider-Ausfall enthält."""
    from tests.labsim import SCENARIOS, LabSimulator

    db = tmp_path / "r.db"
    with Storage.open(db) as storage:
        LabSimulator(next(s for s in SCENARIOS if s.name == "provider_latenz")).run(storage)
    config = tmp_path / "config.toml"
    config.write_text(f'database = "{db.as_posix()}"\n', encoding="utf-8")
    return config


@pytest.mark.usefixtures("fake_network", "restore_logging")
def test_run_records_start_and_stop_and_creates_incident_tables(tmp_path: Path) -> None:
    config = write_config(tmp_path)
    assert runner.invoke(cli.app, ["run", "--config", str(config), "--rounds", "1"]).exit_code == 0
    with Storage.open(tmp_path / "r.db") as db:
        assert [e["type"] for e in db.events()] == ["service_start", "service_stop"]
        assert db.has_incident_tables()
        assert db.incidents() == []


@pytest.mark.usefixtures("fake_network")
def test_status_without_database(tmp_path: Path) -> None:
    result = runner.invoke(cli.app, ["status", "--config", str(write_config(tmp_path))])
    assert result.exit_code == 1
    assert "Erst 'rootping run' starten" in result.output


@pytest.mark.usefixtures("fake_network", "restore_logging")
def test_status_after_a_run_shows_current_state(tmp_path: Path) -> None:
    config = write_config(tmp_path)
    runner.invoke(cli.app, ["run", "--config", str(config), "--rounds", "1"])
    result = runner.invoke(cli.app, ["status", "--config", str(config)])
    assert result.exit_code == 0, result.output
    assert "Aktueller Stand" in result.output
    assert "Gerät/Netz:     TESTPC (192.168.1.20), Router 192.168.1.1 über eth0" in result.output
    assert "ping_internet  1.1.1.1         OK" in result.output
    assert "Letzte Stunde" in result.output
    assert "Störungen: bisher keine." in result.output


@pytest.mark.usefixtures("fake_network")
def test_status_lists_incidents_with_diagnosis(tmp_path: Path) -> None:
    config = outage_db(tmp_path)
    db = tmp_path / "r.db"
    from rootping.analysis.engine import Analyzer
    from rootping.config import Settings

    with Storage.open(db) as storage:
        s = Settings()
        engine = Analyzer(
            storage, storage, thresholds=s.thresholds, incidents=s.incidents, rules=s.rules,
            round_lag_seconds=14,
        )  # fmt: skip
        engine.start_at(None)
        engine.process_new()
        engine.finish()
    result = runner.invoke(cli.app, ["status", "--config", str(config)])
    assert result.exit_code == 0, result.output
    assert "Letzte Störungen" in result.output
    assert "rules: provider" in result.output
    assert "Keine Messungen in den letzten 10 Minuten" in result.output  # simulierte, alte Daten


@pytest.mark.usefixtures("fake_network")
def test_analyze_replays_without_saving(tmp_path: Path) -> None:
    config = outage_db(tmp_path)
    result = runner.invoke(cli.app, ["analyze", "--config", str(config), "--since", "all", "-d"])
    assert result.exit_code == 0, result.output
    assert "Es wurde nichts gespeichert" in result.output
    assert "Störungen: 1 (provider 1)" in result.output
    assert "Empfehlung:" in result.output
    assert "Beleg:" in result.output
    with Storage.open(tmp_path / "r.db") as db:
        assert db.incidents() == []


@pytest.mark.usefixtures("fake_network")
def test_analyze_rejects_unclear_period(tmp_path: Path) -> None:
    config = outage_db(tmp_path)
    result = runner.invoke(cli.app, ["analyze", "--config", str(config), "--since", "gestern"])
    assert result.exit_code == 2
    assert "Beispiele: 30m, 24h, 7d, all" in result.output


class _FakeServer:
    """Statt eines echten Servers: endet sofort wie nach Strg+C."""

    closed = False

    def serve_forever(self) -> None:
        raise KeyboardInterrupt

    def server_close(self) -> None:
        _FakeServer.closed = True


@pytest.mark.usefixtures("restore_logging")
def test_web_starts_and_stops(
    fake_network: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[str] = []
    monkeypatch.setattr(cli, "make_server", lambda app: _FakeServer())
    monkeypatch.setattr(cli.webbrowser, "open", opened.append)

    result = runner.invoke(
        cli.app, ["web", "--config", str(write_config(tmp_path)), "--port", "9999"]
    )

    assert result.exit_code == 0, result.output
    assert "http://127.0.0.1:9999/" in result.output
    assert "Erst 'rootping run' starten" in result.output  # noch keine Datenbank
    assert opened == ["http://127.0.0.1:9999/"]
    assert _FakeServer.closed


@pytest.mark.usefixtures("restore_logging")
def test_web_reports_busy_port(
    fake_network: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def busy(app: object) -> None:
        raise OSError(98, "Address already in use")

    monkeypatch.setattr(cli, "make_server", busy)

    result = runner.invoke(
        cli.app, ["web", "--config", str(write_config(tmp_path)), "--no-browser"]
    )

    assert result.exit_code == 1
    assert "--port" in result.output
