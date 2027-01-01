"""``python -m app serve`` and ``worker`` can be stopped also while their start waits for the database (ISS-0099).

They run as real processes, and as the first process of a container: Linux gives that one no SIGTERM as long as it has
no handler for it. A process that is started with the signal ignored is in the same position, on every system.
"""

from __future__ import annotations

import os
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager, suppress
from dataclasses import replace
from pathlib import Path

import pytest
import uvicorn
from conftest import make_settings

from app import __main__ as command_line
from app.config import ROOT

TIMEOUT = 60.0  # a deadline for what should happen at once, not a wait
DOCKER_WAITS = 10.0  # seconds from SIGTERM until it kills
AS_FIRST_PROCESS = ["/bin/sh", "-c", 'trap "" TERM; exec "$@"', "sh"]


@contextmanager
def started(command: str, database_url: str, log: Path) -> Iterator[subprocess.Popen[bytes]]:
    inherited = {k: v for k, v in os.environ.items() if not k.startswith(("LODGR_", "DATABASE_URL"))}
    configured = {
        "LODGR_MODE": "test",
        "DATABASE_URL": database_url,
        "LODGR_DOCUMENTS_DIR": str(log.parent / "documents"),
    }
    with log.open("wb") as output:
        process = subprocess.Popen(  # noqa: S603 - fixed argv
            [*AS_FIRST_PROCESS, sys.executable, "-m", "app", command],
            cwd=ROOT,
            env=inherited | configured,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
    try:
        yield process
    finally:
        process.kill()
        process.wait()


@pytest.mark.parametrize(
    ("command", "number"),
    [("serve", signal.SIGTERM), ("serve", signal.SIGINT), ("worker", signal.SIGTERM)],
)
def test_a_start_that_waits_for_the_database_can_be_stopped(
    command: str, number: signal.Signals, tmp_path: Path
) -> None:
    log = tmp_path / "log.txt"
    with socket.create_server(("127.0.0.1", 0)) as database:
        database.settimeout(TIMEOUT)
        url = f"postgresql+psycopg://lodgr@127.0.0.1:{database.getsockname()[1]}/lodgr"
        with started(command, url, log) as process:
            connection, _ = database.accept()  # and never answers
            with connection:
                process.send_signal(number)
                assert process.wait(DOCKER_WAITS) == 0, log.read_text()
    assert "stopped while it waited for the database" in log.read_text()


def test_a_start_that_waits_for_a_locked_file_can_be_stopped(tmp_path: Path) -> None:
    """SQLite waits 30 s for another process's lock, in one call that no signal ends."""
    log, file = tmp_path / "log.txt", tmp_path / "lodgr.db"
    with closing(sqlite3.connect(file, isolation_level=None)) as other:
        other.execute("PRAGMA journal_mode=WAL")
        other.execute("BEGIN IMMEDIATE")
        with started("serve", f"sqlite:///{file}", log) as process:
            time.sleep(2.0)  # it waits by then; were it late, it would only stop sooner
            deadline = time.monotonic() + DOCKER_WAITS
            while process.poll() is None and time.monotonic() < deadline:
                process.terminate()  # again, for one that comes before the handler is lost
                with suppress(subprocess.TimeoutExpired):
                    process.wait(0.2)
            assert process.returncode == 0, log.read_text()
    assert "stopped while it waited for the database" in log.read_text()


@pytest.fixture
def unheard() -> Iterator[list[int]]:
    """The signals that find no handler of Lodgr's: here they are noted, and do not end the tests."""
    found: list[int] = []
    numbers = (signal.SIGTERM, signal.SIGINT)
    were = [signal.signal(number, lambda n, _frame: found.append(n)) for number in numbers]
    yield found
    for number, handler in zip(numbers, were, strict=True):
        signal.signal(number, handler)


def test_a_server_that_is_told_to_stop_during_its_start_does_not_start(
    unheard: list[int], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also when its tables are ready just then. A server that does start hears signals as it always did."""
    ran = []

    def run(*_args: object, **_kwargs: object) -> None:
        ran.append("server")
        signal.raise_signal(signal.SIGTERM)
        signal.raise_signal(signal.SIGINT)

    monkeypatch.setattr(uvicorn, "run", run)
    monkeypatch.setattr(command_line, "load_settings", lambda: make_settings(tmp_path))
    monkeypatch.setattr(command_line, "_set_up_tables", lambda _: os.kill(os.getpid(), signal.SIGTERM))
    assert (command_line._serve(reload=False), ran, unheard) == (0, [], [])
    monkeypatch.setattr(command_line, "_set_up_tables", lambda _: None)
    assert (command_line._serve(reload=False), ran) == (0, ["server"])
    assert unheard == [signal.SIGTERM, signal.SIGINT]


@pytest.mark.parametrize("wrong", [{"model_provider": "nobody's"}, {"document_key": ""}])
def test_a_start_that_will_be_refused_leaves_the_database_untouched(
    wrong: dict[str, str], tmp_path: Path
) -> None:
    """``create_app`` refuses it and says why (unit/test_config_connectors_sim.py, unit/test_documents.py)."""
    file = tmp_path / "lodgr.db"
    settings = make_settings(tmp_path, DATABASE_URL=f"sqlite:///{file}")
    command_line._set_up_tables(replace(settings, **wrong))
    assert not file.exists()
    command_line._set_up_tables(settings)
    assert file.exists()
