"""Fixtures for Team 1's acceptance suite. Helpers and the harness live in acceptance_support.py."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from tests.acceptance_support import (
    Harness,
    SimServer,
    empty_database,
    join_simulators,
    make_settings,
    shared_database_url,
)


@pytest.fixture(scope="session", autouse=True)
def _no_simulator_outlives_the_session() -> Iterator[None]:
    yield
    join_simulators()


@pytest.fixture
def harness_factory(tmp_path: Path) -> Iterator[Callable[..., Harness]]:
    """Build a Harness with optional settings overrides (one app per test).

    Every app a test builds shares one database: its tmp_path SQLite file, or the database named by
    ``LODGR_TEST_DATABASE_URL``, which is emptied before the test's first app is built (a shared
    database outlives tmp_path). Each app's engine is disposed afterwards, so a PostgreSQL run does
    not hold a pool of connections per finished test."""
    opened: list[TestClient] = []
    emptied: list[str] = []

    def build(**env: str) -> Harness:
        settings = make_settings(tmp_path, **env)
        if settings.database_url == shared_database_url() and not emptied:
            empty_database(settings.database_url)
            emptied.append(settings.database_url)
        client = TestClient(create_app(settings))
        client.__enter__()
        opened.append(client)
        return Harness(api=client, settings=settings)

    yield build
    for client in opened:
        client.__exit__(None, None, None)
        client.app.state.factory.kw["bind"].dispose()  # type: ignore[attr-defined]


@pytest.fixture
def harness(harness_factory: Callable[..., Harness]) -> Harness:
    return harness_factory()


@pytest.fixture
def start_simulator() -> Iterator[Callable[[Path], str]]:
    """Start a simulator against a golden dataset directory; returns its base URL."""
    servers: list[SimServer] = []

    def start(data_dir: Path) -> str:
        server = SimServer(data_dir)
        server.start()
        servers.append(server)
        return server.base_url

    yield start
    for server in servers:
        server.stop()
