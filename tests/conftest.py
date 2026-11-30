"""Fixtures for Team 1's acceptance suite. Helpers and the harness live in acceptance_support.py."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from tests.acceptance_support import Harness, SimServer, make_settings


@pytest.fixture
def harness_factory(tmp_path: Path) -> Iterator[Callable[..., Harness]]:
    """Build a Harness with optional settings overrides (one app per test)."""
    opened: list[TestClient] = []

    def build(**env: str) -> Harness:
        settings = make_settings(tmp_path, **env)
        client = TestClient(create_app(settings))
        client.__enter__()
        opened.append(client)
        return Harness(api=client, settings=settings)

    yield build
    for client in opened:
        client.__exit__(None, None, None)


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
