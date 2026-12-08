"""Tests für das Störungslabor ohne echte Namespaces (laufen auch unter Windows).

Die echten Namespaces mit netem prüft der CI-Job ``labor`` auf Linux mit
``rootping lab check`` und einem kurzen Laborlauf (``docs/labor.md``).
"""

import re
import signal
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import dns.exception
import dns.message
import dns.rdatatype
import pytest
from typer.testing import CliRunner

from rootping import cli
from rootping.analysis.model import Diagnosis, LabRun, Layer, Source
from rootping.config import Settings, load_settings
from rootping.lab import check, dnsserver, report, runner, scenarios, sim, summary
from rootping.lab import topology as topo
from rootping.lab.scenarios import Action, Fault, Pulse, Scenario
from rootping.lab.topology import LabError, Topology
from rootping.storage import Storage

DOCS = Path(__file__).parents[1] / "docs"
T0 = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)

cli_runner = CliRunner()


# --- Szenarien ------------------------------------------------------------------


def _doc_table() -> dict[str, tuple[int, list[str]]]:
    """Liest die Szenario-Tabelle aus docs/diagnose.md: Name → (Nummer, erwartete Schichten)."""
    text = (DOCS / "diagnose.md").read_text(encoding="utf-8")
    section = text.split("## Testszenarien fürs Labor", 1)[1].split("###", 1)[0]
    rows = {}
    for line in section.splitlines():
        match = re.match(r"\| (\d+) \| `(\w+)` \|.*\| (.+) \|$", line)
        if match:
            layers = re.findall(r"`(\w+)`", match.group(3))
            rows[match.group(2)] = (int(match.group(1)), layers)
    return rows


def test_scenarios_match_docs() -> None:
    table = _doc_table()
    assert len(table) == 14
    assert {s.name for s in scenarios.SCENARIOS} == set(table)
    for s in scenarios.SCENARIOS:
        number, layers = table[s.name]
        assert s.number == number
        assert [s.expected.value, *(layer.value for layer in s.expected_other)] == layers


def test_scenarios_use_known_links_once() -> None:
    for s in scenarios.SCENARIOS:
        links = [f.link for f in s.faults]
        assert set(links) <= set(topo.LINKS), s.name
        assert len(links) == len(set(links)), f"{s.name}: zwei Störungen auf einem Abschnitt"


def test_find_by_name_number_and_all() -> None:
    assert [s.name for s in scenarios.find(["7", "provider_latenz"])] == [
        "dns_aus",
        "provider_latenz",
    ]
    assert len(scenarios.find(["all"])) == 14
    with pytest.raises(KeyError):
        scenarios.find(["gibt_es_nicht"])


def test_pulse_and_describe() -> None:
    pulse = Pulse(every_s=30, for_s=3)
    assert pulse.active(0)
    assert pulse.active(2.9)
    assert not pulse.active(3)
    assert pulse.active(31)
    aussetzer = scenarios.find(["aussetzer"])[0]
    assert aussetzer.describe() == ["wan: loss 100% (alle 30 s für 3 s)"]
    assert scenarios.find(["normal"])[0].describe() == ["keine Störung"]


# --- Topologie ------------------------------------------------------------------


def test_setup_commands_build_every_namespace_and_route() -> None:
    cmds = [" ".join(c) for c in topo.setup_commands()]
    for node in topo.NODES:
        assert f"ip netns add rp-{node}" in cmds
    assert "ip -n rp-client route add default via 10.10.1.1" in cmds
    assert any("ping_group_range" in c and "rp-client" in c for c in cmds)
    assert sum("ip_forward" in c for c in cmds) == len(topo.FORWARDING)


def test_addresses_of_targets_are_on_veths() -> None:
    addresses = {addr.split("/")[0] for v in topo.VETHS for addr in (v.a_addr, v.b_addr)}
    for address in (topo.CLIENT, topo.ROUTER, topo.ZIEL_A, topo.ZIEL_B, topo.DNS):
        assert address in addresses


def test_fault_commands() -> None:
    (cmd,) = topo.fault_commands(Fault("wan", "loss 5%"))
    assert cmd == [
        "ip",
        "netns",
        "exec",
        "rp-isp",
        "tc",
        "qdisc",
        "replace",
        "dev",
        "wan0",
        "root",
        "netem",
        "loss",
        "5%",
    ]
    prio, netem, flt = topo.fault_commands(Fault("lan", "delay 30ms", only_router_icmp=True))
    assert "prio" in prio
    assert "netem" in netem
    assert " ".join(flt).endswith(
        f"match ip src {topo.ROUTER}/32 match ip protocol 1 0xff flowid 1:3"
    )
    with pytest.raises(KeyError):
        topo.fault_commands(Fault("gibt_es_nicht", "loss 1%"))


class RecordingRunner:
    """Merkt sich Befehle; Befehle mit einem Wort aus ``fail`` schlagen fehl."""

    def __init__(self, fail: Sequence[str] = ()) -> None:
        self.commands: list[str] = []
        self.fail = fail

    def __call__(self, args: Sequence[str]) -> None:
        line = " ".join(args)
        self.commands.append(line)
        if any(word in line for word in self.fail):
            raise LabError(f"gescheitert: {line}")


def test_topology_teardown_and_clear_ignore_errors() -> None:
    rec = RecordingRunner(fail=("del",))
    t = Topology(rec)
    t.teardown()
    t.clear("wan")
    assert len(rec.commands) == len(topo.NODES) + 1


def test_run_command_reports_failure() -> None:
    with pytest.raises(LabError, match="nicht ausführbar"):
        topo.run_command(["rootping-gibt-es-nicht-als-programm"])


# --- DNS-Server -----------------------------------------------------------------


def test_dns_answer_gives_a_record_with_ttl_zero() -> None:
    query = dns.message.make_query("example.com", "A")
    reply = dns.message.from_wire(dnsserver.answer(query.to_wire(), "10.20.1.10"))
    assert reply.id == query.id
    (rrset,) = reply.answer
    assert rrset.ttl == 0
    assert [r.to_text() for r in rrset] == ["10.20.1.10"]


def test_dns_answer_ignores_other_types() -> None:
    query = dns.message.make_query("example.com", "AAAA")
    reply = dns.message.from_wire(dnsserver.answer(query.to_wire(), "10.20.1.10"))
    assert reply.answer == []


def test_dns_forward_passes_reply_and_keeps_id() -> None:
    query = dns.message.make_query("example.com", "A")

    def send(q: dns.message.Message, server: str, timeout: float) -> dns.message.Message:
        assert server == "10.20.3.53"
        reply = dns.message.from_wire(dnsserver.answer(q.to_wire(), "1.2.3.4"))
        reply.id = 4711  # absichtlich falsch: die Weiterleitung setzt die ID der Anfrage
        return reply

    wire = dnsserver.forward(query.to_wire(), "10.20.3.53", send=send)
    assert wire is not None
    reply = dns.message.from_wire(wire)
    assert reply.id == query.id
    assert reply.answer[0].rdtype == dns.rdatatype.A


def test_dns_forward_without_reply_answers_nothing() -> None:
    def send(q: dns.message.Message, server: str, timeout: float) -> dns.message.Message:
        raise dns.exception.Timeout

    query = dns.message.make_query("example.com", "A")
    assert dnsserver.forward(query.to_wire(), "10.20.3.53", send=send) is None


# --- Laborlauf ------------------------------------------------------------------


def test_lab_config_is_valid_and_uses_lab_targets(tmp_path: Path) -> None:
    path = tmp_path / "lab.toml"
    path.write_text(runner.lab_config(tmp_path / "lauf.db"), encoding="utf-8")
    settings = load_settings(path)
    assert settings.database_path() == tmp_path / "lauf.db"
    assert settings.probes.ping_internet.targets == [topo.ZIEL_A, topo.ZIEL_B]
    assert settings.probes.dns_lookup.targets == ["gateway", topo.DNS]
    assert settings.thresholds == Settings().thresholds, "Labor misst mit den Standardschwellen"


class FakeProcess:
    """Steht für einen laufenden Prozess; endet auf Strg+C."""

    def __init__(self, args: Sequence[str]) -> None:
        self.args = list(args)
        self.code: int | None = None
        self.pid = 1

    def poll(self) -> int | None:
        return self.code

    def send_signal(self, sig: int) -> None:
        assert sig == signal.SIGINT
        self.code = 0

    def wait(self, timeout: float | None = None) -> int:
        return self.code or 0

    def kill(self) -> None:
        self.code = -9


class FakeTopology(Topology):
    """Merkt sich Störungen und gestartete Programme, ohne Namespaces."""

    def __init__(self) -> None:
        self.rec = RecordingRunner()
        super().__init__(self.rec)
        self.started: list[tuple[str, FakeProcess]] = []

    def popen(self, node: str, args: Sequence[str], output: Any) -> Any:
        process = FakeProcess(args)
        self.started.append((node, process))
        return process


class FakeClock:
    """Uhr, die nur beim Warten weiterläuft."""

    def __init__(self) -> None:
        self.now = 0.0

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def monotonic(self) -> float:
        return self.now


def _lab(
    tmp_path: Path, phases: runner.Phases | None = None
) -> tuple[runner.LabRunner, FakeTopology]:
    fake, clock = FakeTopology(), FakeClock()
    lab = runner.LabRunner(
        tmp_path,
        phases or runner.Phases(before_s=5, during_s=10, after_s=5, long_s=20),
        topology=fake,
        python="python",
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    return lab, fake


def test_run_applies_and_clears_faults_and_stores_lab_run(tmp_path: Path) -> None:
    lab, fake = _lab(tmp_path)
    scenario = scenarios.find(["kombiniert"])[0]
    db = lab.run(scenario, repeat=2)

    tc = [c for c in fake.rec.commands if " tc " in c]
    assert "qdisc replace dev wan0 root netem loss 2%" in tc[0]
    assert "qdisc replace dev eth0 root netem delay 200ms" in tc[1]
    assert all("qdisc del" in c for c in tc[2:])
    assert fake.rec.commands[-1] == "ip netns del rp-dns"  # am Ende abgebaut

    measuring = next(p for node, p in fake.started if node == "client")
    assert measuring.args[-3:] == ["run", "--config", str(db.with_suffix(".toml"))]
    assert measuring.code == 0, "rootping run wurde mit Strg+C beendet"

    with Storage.open(db, read_only=True) as storage:
        (run,) = storage.lab_runs()
    assert run.scenario == "kombiniert"
    assert run.expected_layer is Layer.PROVIDER
    assert run.expected_other == [Layer.DNS]
    assert run.params["repeat"] == 2
    assert run.params["faults"] == ["wan: loss 2%", "dns: delay 200ms"]


def test_run_stops_and_restarts_dns_service(tmp_path: Path) -> None:
    lab, fake = _lab(tmp_path)
    lab.run(scenarios.find(["dns_router_aus"])[0])
    router_dns = [p for node, p in fake.started if node == "router"]
    assert len(router_dns) == 2, "Weiterleitung angehalten und danach neu gestartet"
    assert router_dns[0].code == 0


def test_run_starts_upload_only_during_fault(tmp_path: Path) -> None:
    lab, fake = _lab(tmp_path)
    lab.run(scenarios.find(["bufferbloat"])[0])
    uploads = [p for node, p in fake.started if node == "client" and "upload" in p.args]
    assert len(uploads) == 1
    assert uploads[0].code == 0


def test_run_pulses_fault(tmp_path: Path) -> None:
    lab, fake = _lab(tmp_path, runner.Phases(before_s=0, during_s=60, after_s=0))
    lab.run(scenarios.find(["aussetzer"])[0])
    tc = [c for c in fake.rec.commands if " tc " in c]
    assert sum("netem loss 100%" in c for c in tc) == 2, "Aussetzer bei 0 s und 30 s"


def test_run_fails_when_measuring_stops(tmp_path: Path) -> None:
    lab, fake = _lab(tmp_path)

    original = fake.popen

    def popen(node: str, args: Sequence[str], output: Any) -> Any:
        process = original(node, args, output)
        if "rootping" in args and "run" in args:
            process.code = 1  # stürzt sofort ab
        return process

    fake.popen = popen  # type: ignore[method-assign]
    with pytest.raises(LabError, match="beendet"):
        lab.run(scenarios.find(["normal"])[0])
    assert fake.rec.commands[-1] == "ip netns del rp-dns", "Netz trotzdem abgebaut"


def test_long_run_uses_long_phase() -> None:
    phases = runner.Phases(during_s=180, long_s=900)
    assert phases.during_for(scenarios.find(["normal"])[0]) == 900
    assert phases.during_for(scenarios.find(["dns_aus"])[0]) == 180


def test_action_effects_cover_all_actions() -> None:
    assert set(runner.ACTION_EFFECTS) == set(Action)


# --- Speicherung und Vorschau ---------------------------------------------------


def _db_with_run(path: Path, expected: Layer, incidents: list[tuple[float, Layer | None]]) -> Path:
    """Datenbank mit Laborlauf (Störung 0 bis 180 s) und Störungen (Beginn, Regel-Schicht)."""
    with Storage.open(path) as storage:
        for offset, layer in incidents:
            start = T0 + timedelta(seconds=offset)
            trigger = {"detected_ts": (start + timedelta(seconds=20)).isoformat()}
            incident_id = storage.open_incident(start, trigger, None)
            if layer is not None:
                storage.add_diagnosis(
                    Diagnosis(incident_id, Source.RULES, layer, "c", "r", 0.5, [], 1, start)
                )
        storage.add_lab_run(LabRun("x", expected, T0, T0 + timedelta(seconds=180)))
    return path


def test_add_lab_run_assigns_incidents(tmp_path: Path) -> None:
    path = _db_with_run(tmp_path / "a.db", Layer.DNS, [(10, Layer.DNS)])
    with Storage.open(path) as storage:
        assert storage.schema_version() >= 4
        second = storage.add_lab_run(LabRun("y", Layer.DNS, T0, T0))
        (run1, run2) = storage.lab_runs()
    assert run2.id == second
    assert run1.scenario == "x"


def test_summary_hit_detection_and_false_alarm(tmp_path: Path) -> None:
    path = _db_with_run(
        tmp_path / "a.db", Layer.PROVIDER, [(-200, Layer.HEIMNETZ), (15, Layer.PROVIDER)]
    )
    result = summary.summarize(path)
    assert result is not None
    assert result.hit
    assert result.rules_layer is Layer.PROVIDER
    assert result.detection_s == 35
    assert result.in_phase == 1
    assert result.false_alarms == 1


def test_summary_expected_no_fault(tmp_path: Path) -> None:
    quiet = summary.summarize(_db_with_run(tmp_path / "q.db", Layer.KEINE_STOERUNG, []))
    wrong = summary.summarize(
        _db_with_run(tmp_path / "w.db", Layer.KEINE_STOERUNG, [(30, Layer.HEIMNETZ)])
    )
    assert quiet is not None
    assert quiet.hit
    assert quiet.rules_layer is None
    assert wrong is not None
    assert not wrong.hit


def test_summary_folder_skips_databases_without_lab_run(tmp_path: Path) -> None:
    _db_with_run(tmp_path / "1.db", Layer.DNS, [(5, Layer.DNS)])
    with Storage.open(tmp_path / "2.db"):
        pass
    assert [r.path.name for r in summary.summarize_folder(tmp_path)] == ["1.db"]


# --- Prüfung und CLI -------------------------------------------------------------


def test_check_all_ok_with_fake_measurements() -> None:
    fake = FakeTopology()
    delayed: dict[str, bool] = {"wan": False, "lan": False}
    original_apply, original_clear = fake.apply, fake.clear

    def apply(fault: Fault) -> None:
        delayed[fault.link] = True
        original_apply(fault)

    def clear(link: str) -> None:
        delayed[link] = False
        original_clear(link)

    fake.apply, fake.clear = apply, clear  # type: ignore[method-assign]

    def measure(kind: str, target: str) -> str:
        if kind == "dns":
            return "2.0"
        if delayed["wan"] and target == topo.ZIEL_A:
            return "100.4"
        if delayed["lan"] and target == topo.ROUTER:
            return "51.0"
        return "0.1"

    steps = check.run_check("python", fake, measure, sleep=lambda _s: None)
    assert all(step.ok for step in steps), steps
    assert len(steps) == 8


def test_check_reports_missing_netem() -> None:
    fake = FakeTopology()
    fake.rec.fail = ("netem",)
    steps = check.run_check("python", fake, lambda kind, target: "0.1", sleep=lambda _s: None)
    netem = next(s for s in steps if s.name.startswith("netem"))
    assert not netem.ok
    assert "gescheitert" in netem.detail


def test_cli_lab_list() -> None:
    result = cli_runner.invoke(cli.app, ["lab", "list"])
    assert result.exit_code == 0
    assert len(result.output.strip().splitlines()) == 14
    assert "provider+dns" in result.output


def test_cli_lab_run_needs_linux(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("rootping.lab.cli.sys.platform", "win32")
    result = cli_runner.invoke(cli.app, ["lab", "run", "normal"])
    assert result.exit_code == 2
    assert "WSL2" in result.output


def test_cli_lab_run_unknown_scenario() -> None:
    result = cli_runner.invoke(cli.app, ["lab", "run", "gibt_es_nicht"])
    assert result.exit_code == 2


def test_cli_lab_summary(tmp_path: Path) -> None:
    _db_with_run(tmp_path / "lauf.db", Layer.DNS, [(5, Layer.DNS)])
    result = cli_runner.invoke(cli.app, ["lab", "summary", str(tmp_path)])
    assert result.exit_code == 0
    assert "Treffer der Regeln: 1 von 1" in result.output


def test_scenario_type_is_frozen() -> None:
    s = cast(Any, scenarios.SCENARIOS[0])
    with pytest.raises(AttributeError):
        s.name = "anders"
    assert isinstance(scenarios.SCENARIOS[0], Scenario)


# --- Demo (Simulation) ----------------------------------------------------------


def test_parse_netem_reads_all_scenario_parameters() -> None:
    assert sim.parse_netem("delay 20ms 30ms") == sim.NetemParams(delay_ms=20, jitter_ms=30)
    assert sim.parse_netem("loss 5%").loss == pytest.approx(0.05)
    queue = sim.parse_netem("rate 5mbit limit 100").queue_ms
    assert queue == pytest.approx(240)
    for s in scenarios.SCENARIOS:
        sim.simulated_faults(s)  # jede Störung der Szenarien kennt die Simulation
    with pytest.raises(ValueError, match="kennt die Simulation nicht"):
        sim.parse_netem("corrupt 1%")


@pytest.mark.parametrize(
    ("name", "rules"),
    [
        ("normal", None),
        ("heimnetz_verlust", Layer.HEIMNETZ),
        ("provider_latenz", Layer.PROVIDER),
        ("ziel_verlust", Layer.ZIEL),
        ("dns_router_aus", Layer.DNS),
        ("bufferbloat", Layer.PROVIDER),
        # Erwartung aus docs/diagnose.md: Die Regeln liegen hier falsch (Router-Ping auffällig).
        ("router_ping_langsam", Layer.HEIMNETZ),
    ],
)
def test_demo_runs_real_detection_on_simulated_network(
    tmp_path: Path, name: str, rules: Layer | None
) -> None:
    scenario = scenarios.find([name])[0]
    path = sim.run_demo(scenario, tmp_path, runner.Phases(), seed=1, now=lambda: T0)
    result = summary.summarize(path)
    assert result is not None
    assert result.rules_layer is rules
    assert result.false_alarms == 0
    assert result.run.params["mode"] == "simulation"
    assert result.hit is (name != "router_ping_langsam")


def test_cli_lab_demo(tmp_path: Path) -> None:
    result = cli_runner.invoke(cli.app, ["lab", "demo", "dns_aus", "5", "--out", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "Treffer der Regeln: 2 von 2" in result.output
    assert len(list(tmp_path.glob("*-demo.db"))) == 2


# --- Bericht ----------------------------------------------------------------------


def test_report_table_and_confusion_matrix(tmp_path: Path) -> None:
    for name in ("provider_latenz", "router_ping_langsam", "grenzwert"):
        sim.run_demo(scenarios.find([name])[0], tmp_path, runner.Phases(), seed=1, now=lambda: T0)
    results = summary.summarize_folder(tmp_path)
    rows = {row.name: row for row in report.scenario_rows(results)}
    assert rows["provider_latenz"].hits == 1
    assert rows["router_ping_langsam"].answers == {Layer.HEIMNETZ: 1}
    assert rows["grenzwert"].answers == {Layer.KEINE_STOERUNG: 1}, "keine Störung erkannt"

    matrix = report.confusion(results)
    assert matrix[Layer.PROVIDER] == {Layer.PROVIDER: 1, Layer.KEINE_STOERUNG: 1}
    assert matrix[Layer.KEINE_STOERUNG] == {Layer.HEIMNETZ: 1}

    text = report.markdown(results, T0, str(tmp_path))
    assert "Treffer der Regeln: 1 von 3 Läufen" in text
    assert "Art: simulation" in text
    assert "| `provider` | · | **1** |" in text


def test_report_warns_about_mixed_folder(tmp_path: Path) -> None:
    sim.run_demo(scenarios.find(["dns_aus"])[0], tmp_path, runner.Phases(), seed=1, now=lambda: T0)
    _db_with_run(tmp_path / "echt.db", Layer.DNS, [(5, Layer.DNS)])
    text = report.markdown(summary.summarize_folder(tmp_path), T0, "x")
    assert "simulierte und echte Läufe" in text


def test_cli_lab_report_writes_file(tmp_path: Path) -> None:
    _db_with_run(tmp_path / "lauf.db", Layer.DNS, [(5, Layer.DNS)])
    out = tmp_path / "bericht" / "labor.md"
    result = cli_runner.invoke(cli.app, ["lab", "report", str(tmp_path), "--output", str(out)])
    assert result.exit_code == 0, result.output
    assert "Treffer der Regeln: 1 von 1" in out.read_text(encoding="utf-8")
