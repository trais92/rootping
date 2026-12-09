"""Texte für ``rootping status`` und ``rootping analyze``.

Die Funktionen hier sammeln Daten und bauen daraus Textzeilen. Sie geben nichts
aus; das macht die CLI. So bleibt die CLI dünn, und die Texte sind ohne
Konsole testbar. Zeiten werden in der **Ortszeit des Rechners** angezeigt,
gespeichert ist alles in UTC.
"""

from collections import Counter
from collections.abc import Iterable
from datetime import datetime, timedelta

from rootping.analysis.anomaly import METRIC_LABELS, ThresholdsSettings, assess, describe
from rootping.analysis.engine import MemorySink, Notice, StreamStats, count_round
from rootping.analysis.model import Diagnosis, EndReason, Incident, Measurement
from rootping.storage import Storage

RECENT_MINUTES = 10
"""``status`` zeigt nur Messreihen, die in den letzten so vielen Minuten gemessen wurden."""

REASON_TEXT = {
    EndReason.RESOLVED: "wieder unauffällig",
    EndReason.GAP: "Messlücke",
    EndReason.NETWORK_CHANGE: "Netzwechsel",
    EndReason.SERVICE_STOP: "Messdienst beendet",
}
"""Lesbare Gründe für das Ende einer Störung."""

RULE_TEXT = {"anhaltend": "anhaltend auffällig", "gehaeuft": "gehäuft auffällig"}
"""Lesbare Namen der Öffnungsregeln."""


def local(ts: datetime) -> str:
    """Zeitpunkt in Ortszeit, z. B. ``29.11. 14:03:20``."""
    return ts.astimezone().strftime("%d.%m. %H:%M:%S")


def duration(seconds: float) -> str:
    """Dauer lesbar, z. B. ``3 min 30 s`` oder ``1 h 05 min``."""
    seconds = max(0, round(seconds))
    if seconds < 60:
        return f"{seconds} s"
    minutes, rest = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes} min {rest:02d} s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min"


def format_values(m: Measurement) -> str:
    """Messwerte einer Runde in einer Zeile, nur die Werte, die es für die Messart gibt."""

    def ms(value: float | None) -> str:
        return "–" if value is None else f"{value:.1f} ms"

    parts = [f"ø {ms(m.latency_ms)}"]
    if m.max_ms is not None:
        parts.append(f"max {ms(m.max_ms)}")
    if m.loss_pct is not None:
        parts.append(f"Verlust {m.loss_pct:.1f} %")
    if m.jitter_ms is not None:
        parts.append(f"Jitter {ms(m.jitter_ms)}")
    if m.error:
        parts.append(f"Fehler {m.error}")
    return "  ".join(parts)


def notice_text(notice: Notice) -> str:
    """Formatiert eine Meldung des Analyse-Motors als eine Zeile (Konsole von ``rootping run``)."""
    inc = notice.incident
    if notice.kind == "opened":
        t = inc.trigger
        return (
            f"Störung #{inc.id} beginnt {local(inc.start_ts)}: {t.get('probe')} → "
            f"{t.get('target')} ({RULE_TEXT.get(str(t.get('rule')), t.get('rule'))})"
        )
    if notice.kind == "closed":
        reason = REASON_TEXT[inc.end_reason] if inc.end_reason else "?"
        end = local(inc.end_ts) if inc.end_ts else "?"
        return f"Störung #{inc.id} endet {end} ({reason})"
    d = notice.diagnosis
    if d is None:
        return f"Störung #{inc.id}: Diagnose fehlt"
    return f"Störung #{inc.id}, Regel-Diagnose: {d.layer} – {d.cause}"


def incident_line(inc: Incident, now: datetime) -> str:
    """Eine Zeile pro Störung: Nummer, Zeitraum, Dauer, Ende, Auslöser."""
    t = inc.trigger
    trigger = f"{t.get('probe')} → {t.get('target')}, {t.get('rule')}"
    if inc.end_ts is None:
        span = f"seit {local(inc.start_ts)} ({duration((now - inc.start_ts).total_seconds())})"
        return f"#{inc.id}  OFFEN {span}, ausgelöst durch {trigger}"
    reason = REASON_TEXT[inc.end_reason] if inc.end_reason else "?"
    length = duration((inc.end_ts - inc.start_ts).total_seconds())
    return (
        f"#{inc.id}  {local(inc.start_ts)} – {local(inc.end_ts)} ({length}, {reason}), "
        f"ausgelöst durch {trigger}"
    )


def diagnosis_lines(d: Diagnosis, *, details: bool = False) -> list[str]:
    """Diagnose in ein bis zwei Zeilen, mit ``details`` auch Empfehlung und Belege."""
    certainty = f", Sicherheit {d.confidence:.2f}" if d.confidence is not None else ""
    lines = [f"    {d.source}: {d.layer}{certainty} – {d.cause}"]
    if details:
        lines.append(f"      Empfehlung: {d.recommendation}")
        lines += [f"      Beleg: {e.get('note')}" for e in d.evidence]
    return lines


def diagnosis_report(d: Diagnosis) -> list[str]:
    """Ausführliche Diagnose für ``rootping diagnose``: Ergebnis, Schritte, Belege, Kosten."""
    other = (
        f" (dazu: {', '.join(layer.value for layer in d.other_layers)})" if d.other_layers else ""
    )
    certainty = f"{d.confidence:.2f}" if d.confidence is not None else "–"
    lines = [
        f"Diagnose #{d.id} von {d.source.value}, {local(d.created_ts)}",
        f"  Ergebnis:   {d.layer.value}{other}, Sicherheit {certainty}",
        f"  Ursache:    {d.cause}",
        "  Schritte:",
    ]
    steps = [s.strip() for s in d.recommendation.split("\n") if s.strip()]
    lines += [f"    {i}. {step}" for i, step in enumerate(steps, start=1)]
    if d.evidence:
        lines.append("  Belege:")
        for e in d.evidence:
            ref = f" (Runde #{e['measurement_id']})" if e.get("measurement_id") else ""
            lines.append(f"    - {e.get('note')}{ref}")
    if d.model:
        cost = f"{d.cost_usd:.4f} $" if d.cost_usd is not None else "unbekannt"
        lines.append(
            f"  Modell {d.model}, Tokens {d.tokens_in} → {d.tokens_out}, Kosten {cost}, "
            f"Dauer {d.duration_ms / 1000:.1f} s"
        )
        calls = d.details.get("tool_calls", [])
        if calls:
            names = ", ".join(str(c.get("name")) for c in calls)
            lines.append(f"  Werkzeuge ({len(calls)}): {names}")
    return lines


def _place(storage: Storage) -> str:
    """Beschreibt Gerät und Netz der letzten Messung, z. B. für Daten vom Laptop."""
    [row] = storage.recent_measurements(limit=1)
    context = storage.context(row["context_id"])
    if context is None:
        return "kein Netz erkannt"
    device = f"{context.host or '?'} ({context.local_ip or 'IP unbekannt'})"
    vpn = f", VPN {context.vpn}" if context.vpn else ""
    return f"{device}, Router {context.gateway} über {context.interface}{vpn}"


def status_lines(storage: Storage, thresholds: ThresholdsSettings, now: datetime) -> list[str]:
    """Baut die Ausgabe von ``rootping status``.

    Args:
        storage: Nur lesend geöffnete Datenbank.
        thresholds: Schwellen aus der aktuellen Konfiguration.
        now: Jetzt (UTC).

    Returns:
        Textzeilen für die Konsole.
    """
    lines: list[str] = []
    last = storage.latest_measurement_ts()
    if last is None:
        return ["Noch keine Messungen gespeichert. Erst 'rootping run' starten."]
    lines.append(f"Letzte Messung: {local(last)} (vor {duration((now - last).total_seconds())})")
    lines.append(f"Gerät/Netz:     {_place(storage)}")

    recent = storage.measurements_between(now - timedelta(minutes=RECENT_MINUTES), now)
    latest: dict[tuple[str, str], Measurement] = {}
    for m in recent:
        latest[m.stream] = m  # nach Zeit sortiert: die letzte gewinnt
    lines.append("")
    if not latest:
        lines.append(
            f"Keine Messungen in den letzten {RECENT_MINUTES} Minuten. Läuft der Messdienst?"
        )
    else:
        lines.append("Aktueller Stand (letzte Runde je Messreihe):")
        for (probe, target), m in sorted(latest.items()):
            state, found = assess(m, thresholds)
            label = {"clean": "OK", "anomalous": "AUFFÄLLIG", "unknown": "UNBEKANNT"}[state]
            why = ", ".join(describe(v) for v in found) if found else format_values(m)
            lines.append(f"  {probe:<14} {target:<15} {label:<10} {why}")

    hour = storage.measurements_between(now - timedelta(hours=1), now)
    if hour:
        lines += ["", "Letzte Stunde (auffällige Runden):"]
        lines += _share_lines(_count(hour, thresholds))

    lines.append("")
    if not storage.has_incident_tables():
        lines.append(
            "Störungen: Die Datenbank hat noch keine Störungstabellen. Sie entstehen beim "
            "nächsten Start von 'rootping run' mit dieser Version."
        )
        return lines
    incidents = storage.incidents(limit=5)
    if not incidents:
        lines.append("Störungen: bisher keine.")
        return lines
    lines.append("Letzte Störungen (neueste zuerst):")
    for inc in incidents:
        lines.append(f"  {incident_line(inc, now)}")
        lines += [line for d in storage.diagnoses(inc.id) for line in diagnosis_lines(d)]
    return lines


def _count(
    measurements: Iterable[Measurement], thresholds: ThresholdsSettings
) -> dict[tuple[str, str], StreamStats]:
    """Bewertet und zählt Runden pro Messreihe."""
    stats: dict[tuple[str, str], StreamStats] = {}
    for m in measurements:
        state, found = assess(m, thresholds)
        count_round(stats, m, state, found)
    return stats


def _share_lines(stats: dict[tuple[str, str], StreamStats]) -> list[str]:
    """Eine Zeile pro Messreihe: auffällig/gesamt, Anteil und häufigste Gründe."""
    lines: list[str] = []
    for (probe, target), s in sorted(stats.items()):
        rated = s.rounds - s.unknown
        share = s.anomalous / rated if rated else 0.0
        reasons = _reasons(s.metrics)
        extra = f"  ({reasons})" if reasons else ""
        lines.append(
            f"  {probe:<14} {target:<15} {s.anomalous:>6} von {rated:>6}  {share:>6.1%}{extra}"
        )
    return lines


def _reasons(metrics: Counter[str]) -> str:
    """Häufigste Gründe, z. B. ``Verlust 12×, max 3×, Fehler timeout 1×``."""
    parts: list[str] = []
    for key, count in metrics.most_common():
        name = f"Fehler {key[6:]}" if key.startswith("error:") else METRIC_LABELS.get(key, key)
        parts.append(f"{name} {count}×")
    return ", ".join(parts)


def analyze_lines(
    stats: dict[tuple[str, str], StreamStats],
    sink: MemorySink,
    *,
    period: str,
    now: datetime,
    details: bool = False,
) -> list[str]:
    """Baut die Ausgabe von ``rootping analyze``.

    Args:
        stats: Zähler pro Messreihe aus dem Analyse-Motor.
        sink: Die im Speicher gesammelten Störungen und Diagnosen.
        period: Beschreibung des Zeitraums für die Überschrift.
        now: Jetzt (UTC), für die Dauer offener Störungen.
        details: Auch Empfehlungen und Belege zeigen.

    Returns:
        Textzeilen für die Konsole.
    """
    total = sum(s.rounds for s in stats.values())
    lines = [f"Nachgespielt: {period}, {total} Messrunden. Es wurde nichts gespeichert.", ""]
    if not stats:
        return [*lines, "Keine Messungen in diesem Zeitraum."]
    lines.append("Messreihen (auffällige Runden):")
    lines += _share_lines(stats)

    incidents = sorted(sink.incidents.values(), key=lambda i: i.id)
    by_incident: dict[int, list[Diagnosis]] = {}
    for d in sink.diagnoses:
        by_incident.setdefault(d.incident_id, []).append(d)
    layers = Counter(str(d.layer) for d in sink.diagnoses)
    summary = ", ".join(f"{layer} {count}" for layer, count in layers.most_common())
    lines += ["", f"Störungen: {len(incidents)}" + (f" ({summary})" if summary else "")]
    for inc in incidents:
        lines.append(f"  {incident_line(inc, now)}")
        for d in by_incident.get(inc.id, []):
            lines += diagnosis_lines(d, details=details)
    return lines


def parse_since(text: str, now: datetime) -> datetime | None:
    """Liest Angaben wie ``30m``, ``24h``, ``7d`` oder ``all``.

    Args:
        text: Die Angabe des Nutzers.
        now: Jetzt (UTC).

    Returns:
        Den Startzeitpunkt oder ``None`` für ``all`` (alles).

    Raises:
        ValueError: Bei einer unverständlichen Angabe.
    """
    text = text.strip().lower()
    if text == "all":
        return None
    units = {"m": "minutes", "h": "hours", "d": "days"}
    number, unit = text[:-1], text[-1:]
    if unit not in units or not number.replace(".", "", 1).isdigit():
        raise ValueError(f"Unverständliche Zeitangabe '{text}' (Beispiele: 30m, 24h, 7d, all).")
    return now - timedelta(**{units[unit]: float(number)})
