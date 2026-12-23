"""The product's own processes, run as users run them, for the tests that read what they write
(tests/canaries/test_server_log.py and test_number_spellings.py).

``serve`` runs ``python -m <argv>`` on a free loopback port, sends it requests exactly as written and returns
all it wrote from start to exit, on stdout and stderr alike. ``running`` runs any other command.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote_plus

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import make_engine
from app.models import Tenant
from tests.acceptance_support import ROOT, empty_database

SERVE_WITH_PROBES = ("tests.log_probe", "serve")
START_SECONDS = 60.0  # a deadline, not a wait: a start takes about one second
STOP_SECONDS = 30.0


@dataclass(frozen=True)
class Asked:
    """One request, sent exactly as written, and the identifiers in it."""

    case: str
    target: str
    identifiers: tuple[str, ...] = ()
    method: str = "GET"
    body: dict[str, object] | None = None
    headers: Mapping[str, str] = field(default_factory=dict)


# -- reading a log ---------------------------------------------------------------------------------


def _squashed(text_: str) -> str:
    """Letters and digits only, line by line, with percent-encoding undone: one spelling per number."""
    return re.sub(r"[^0-9A-Z\n]", "", unquote_plus(unquote_plus(text_)).upper())


def _unescaped(text_: str) -> str:
    """``text_`` with the escapes of quoted data undone: ``\\xa0`` and ``\\u202f`` are one space each."""
    plain = unquote_plus(unquote_plus(text_))
    return re.sub(r"\\(?:x([0-9A-Fa-f]{2})|u([0-9A-Fa-f]{4}))", lambda m: chr(int(m[1] or m[2], 16)), plain)


def leaks(log: str, identifiers: tuple[str, ...]) -> list[str]:
    """The identifiers that are in ``log``, read as it stands or with the escapes of quoted data undone."""
    readings = (_squashed(log), _squashed(_unescaped(log)))
    return [i for i in identifiers if any(_squashed(i) in reading for reading in readings)]


# -- running a process -----------------------------------------------------------------------------


class Process:
    """``python -m <argv>`` with stdout and stderr written to one file."""

    def __init__(self, argv: tuple[str, ...], settings: Settings, directory: Path, **env: str) -> None:
        self._path = directory / f"output-{time.monotonic_ns()}.txt"
        inherited = {
            k: v for k, v in os.environ.items() if not k.startswith(("LODGR_", "PYTHON", "DATABASE_URL"))
        }
        configured = {
            "LODGR_MODE": settings.mode.value,
            "LODGR_HOST": "127.0.0.1",
            "DATABASE_URL": settings.database_url,
            "LODGR_PACKS_DIR": str(settings.packs_dir),
            "LODGR_DOCUMENTS_DIR": str(settings.documents_dir),
            "LODGR_MODEL_PROVIDER": settings.model_provider,
            "LODGR_SIM_URL": settings.sim_base_url,
        }
        with self._path.open("wb") as output:
            self._process = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
                [sys.executable, "-m", *argv],
                cwd=ROOT,
                env=inherited | configured | env,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
            )

    @property
    def ended(self) -> bool:
        return self._process.poll() is not None

    def log(self) -> str:
        return self._path.read_text(encoding="utf-8", errors="replace")

    def wait_until(self, condition: Callable[[], bool], what: str) -> None:
        deadline = time.monotonic() + START_SECONDS
        while not condition():
            assert time.monotonic() < deadline, f"no {what} in {START_SECONDS:g}s; output:\n{self.log()}"
            time.sleep(0.02)

    def stop(self) -> None:
        """Ask it to stop, as a deployment does (SIGTERM), so that its last lines are written."""
        self._process.terminate()
        self._process.wait(STOP_SECONDS)

    def kill(self) -> None:
        self._process.kill()
        self._process.wait()


@contextmanager
def running(argv: tuple[str, ...], settings: Settings, directory: Path, **env: str) -> Iterator[Process]:
    process = Process(argv, settings, directory, **env)
    try:
        yield process
    finally:
        process.kill()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def ask(port: int, asked: Asked) -> int:
    """Send ``asked`` with its target untouched (httpx would normalise it); return the status."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=START_SECONDS)
    try:
        body = None if asked.body is None else json.dumps(asked.body)
        headers = {"Content-Type": "application/json"} if body else {}
        connection.request(asked.method, asked.target, body, headers | dict(asked.headers))
        response = connection.getresponse()
        response.read()
        return response.status
    finally:
        connection.close()


def _answers(port: int) -> bool:
    try:
        return ask(port, Asked("ready", "/healthz")) == 200
    except (OSError, http.client.HTTPException):
        return False


@dataclass(frozen=True)
class Served:
    """The status each case got, and all the process wrote from start to exit."""

    answers: dict[str, int]
    log: str


def serve(argv: tuple[str, ...], settings: Settings, directory: Path, asked: list[Asked]) -> Served:
    for _ in range(3):
        port = _free_port()
        with running(argv, settings, directory, LODGR_PORT=str(port)) as server:
            server.wait_until(lambda s=server, p=port: s.ended or _answers(p), "answer")  # type: ignore[misc]
            answers = {} if server.ended else {a.case: ask(port, a) for a in asked}
            if not server.ended:
                server.stop()
                return Served(answers, server.log())
            # Another program took the port before the server did: once more, on another one.
            log = server.log()
            assert "address already in use" in log, f"{argv} did not start, or ended early; output:\n{log}"
    raise AssertionError("no free port in three tries")


# -- the database ----------------------------------------------------------------------------------


def new_database(settings: Settings, firm: str, then: str | None = None) -> None:
    """An empty database with ``firm``, and ``then`` one statement more."""
    empty_database(settings.database_url)
    engine = make_engine(settings.database_url)
    try:
        with Session(engine) as session, session.begin():
            session.add(Tenant(id=firm, name="Canary firm"))
        if then is not None:
            with engine.begin() as conn:
                conn.execute(text(then))
    finally:
        engine.dispose()
