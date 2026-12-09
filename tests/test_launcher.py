"""Tests für ``rootping start``: Erkennung eines laufenden Messdienstes und Port-Suche."""

from datetime import timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from rootping import launcher
from rootping.config import Settings
from rootping.storage import Storage
from rootping.web.server import WebApp
from tests.test_tools import END, lab_db  # noqa: F401 - Fixture wird mitbenutzt


def test_no_database_means_not_running(tmp_path: Path) -> None:
    assert not launcher.measurement_running(tmp_path / "fehlt.db", END, timedelta(seconds=30))


def test_empty_database_means_not_running(tmp_path: Path) -> None:
    path = tmp_path / "leer.db"
    Storage.open(path).close()
    assert not launcher.measurement_running(path, END, timedelta(seconds=30))


def test_fresh_measurements_mean_running(lab_db: Path) -> None:  # noqa: F811
    with Storage.open(lab_db, read_only=True) as storage:
        latest = storage.latest_measurement_ts()
    assert latest is not None
    limit = timedelta(seconds=30)
    assert launcher.measurement_running(lab_db, latest + timedelta(seconds=5), limit)
    assert not launcher.measurement_running(lab_db, latest + timedelta(minutes=5), limit)


def test_fresh_limit_is_two_intervals_but_at_least_30_s() -> None:
    assert launcher.fresh_limit(Settings()) >= timedelta(seconds=30)
    slow = Settings.model_validate({"probes": {"dns_lookup": {"interval": 120}}})
    assert launcher.fresh_limit(slow) == timedelta(seconds=240)


def test_busy_port_moves_to_the_next() -> None:
    tried: list[int] = []

    def fake_make(app: WebApp) -> ThreadingHTTPServer:
        tried.append(app.web.port)
        if len(tried) < 3:
            raise OSError(98, "Address already in use")
        return "server"  # pyright: ignore[reportReturnType]

    assert launcher.start_web(Settings(), make=fake_make) == "server"
    assert tried == [8765, 8766, 8767]


def test_no_free_port_raises() -> None:
    def always_busy(app: WebApp) -> ThreadingHTTPServer:
        raise OSError(98, "Address already in use")

    with pytest.raises(OSError, match="in use"):
        launcher.start_web(Settings(), make=always_busy)
