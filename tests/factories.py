"""Kleine Fabriken für Messrunden in Tests der Auswertung (ohne Datenbank).

Standardwerte sind unauffällig. Ein Test nennt nur, was er ändern will, z. B.
``ping("1.1.1.1", t=20, loss=10)``. ``t`` ist die Sekunde seit :data:`T0`.
"""

from datetime import UTC, datetime, timedelta
from itertools import count

from rootping.analysis.model import Event, Measurement

T0 = datetime(2026, 11, 29, 12, 0, 0, tzinfo=UTC)
ROUTER = "192.168.1.1"

_ids = count(1)


def at(t: float) -> datetime:
    """Zeitpunkt ``t`` Sekunden nach :data:`T0`."""
    return T0 + timedelta(seconds=t)


def ping(
    target: str = "1.1.1.1",
    *,
    t: float = 0,
    avg: float = 15.0,
    loss: float = 0.0,
    jitter: float = 1.0,
    max_ms: float | None = None,
    error: str | None = None,
    context_id: int | None = 1,
) -> Measurement:
    """Eine Ping-Runde; Ziel ``ROUTER`` wird zu ``ping_gateway``, sonst ``ping_internet``."""
    probe = "ping_gateway" if target == ROUTER else "ping_internet"
    if error == "no_reply":
        return Measurement(
            next(_ids), at(t), probe, target, False, loss_pct=100.0, error=error,
            context_id=context_id,
        )  # fmt: skip
    return Measurement(
        next(_ids),
        at(t),
        probe,
        target,
        ok=error is None,
        latency_ms=avg,
        loss_pct=loss,
        jitter_ms=jitter,
        max_ms=max_ms if max_ms is not None else avg + 2,
        error=error,
        context_id=context_id,
    )


def gw(**kwargs: object) -> Measurement:
    """Eine Ping-Runde zum Router (Standard 2 ms)."""
    values: dict[str, object] = {"avg": 2.0}
    values.update(kwargs)
    return ping(ROUTER, **values)  # pyright: ignore[reportArgumentType]


def dns(
    target: str = ROUTER,
    *,
    t: float = 0,
    latency: float | None = 10.0,
    error: str | None = None,
    context_id: int | None = 1,
) -> Measurement:
    """Eine DNS-Runde."""
    return Measurement(
        next(_ids),
        at(t),
        "dns_lookup",
        target,
        ok=error is None,
        latency_ms=latency if error in (None, "blocked") else None,
        error=error,
        context_id=context_id,
    )


def event(kind: str, t: float, context_id: int | None = 1) -> Event:
    """Ein Ereignis wie ``gap`` oder ``service_start``."""
    return Event(next(_ids), at(t), kind, context_id)
