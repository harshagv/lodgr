"""The output of the server and worker processes holds no identifier and no API token, and still says
what happened (ISS-0068).

Sources: CLAUDE.md "Data protection" (PAN, Aadhaar, TFN and bank numbers "never sent to logs, alerts or
model prompts unless the task needs them"), "Canary tests" (fail the build if one appears in a log) and
"API tokens (human decision, 2026-12-02)" (a token never appears in a log).

The rule, for everything the process writes, on stdout and stderr alike (a deployment keeps both):

1. No identifier and no token, whole: not in the line of a request, whatever its answer, nor in what is
   logged of an error nobody expected: its text, its cause, its notes, a statement's parameters.
   Which numbers count follows app/masking.py: the four above and API tokens; not a GSTIN or an ABN
   (unit/test_masking_audit.py keeps a GSTIN readable), and a bank number only after a word that calls it
   one. The last few characters may be shown, as everywhere else.
2. How it is written does not matter: percent-encoded, in lower case, joined to an underscore as in a file
   name, or after the ``\\n`` of quoted data, it is the same number ("Matching errs towards masking",
   app/masking.py).
3. The log stays useful. A request has one line with its method, its path (without the identifier) and its
   status; one without identifiers reads as it always did. An unexpected error has its kind and its
   place in the code. Logging itself never fails.

Left to the fix, and not tested: whether a query is masked or not logged at all, how a line is laid out
beyond the above, which stream it goes to, and whether an error's own words are kept. Not settled by
CLAUDE.md, and not tested: names and notes in a traceback, and which words announce a bank number
(ISS-0068, TEAM 1).

How: ``python -m app serve`` runs as users run it, in a process of its own on a free loopback port, and its
whole output is read once it has stopped. That includes the lines of startup and shutdown, for which there
is no case: they hold the host, the port and the process id, and nothing a request or a client brought.
Each case sends an identifier no other case uses, so a leak names its case. Errors nobody expects come
from a database whose schema has fallen behind (the real command, nothing added) and from
tests/log_probe.py (the same command plus routes and an agent that fail on purpose); neither goes away
when ISS-0067 and ISS-0070 are fixed. All identifiers are synthetic: a ZZZ prefix for a PAN; made-up numbers
with valid check digits for Aadhaar and TFN, which the masker requires.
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

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api import create_app
from app.config import Settings
from app.db import make_engine
from app.models import Tenant
from tests.acceptance_support import ROOT, Harness, empty_database, make_settings

FIRM = "firm-canary"
SERVE = ("app", "serve")
SERVE_WITH_PROBES = ("tests.log_probe", "serve")
WORK_WITH_PROBES = ("tests.log_probe", "worker")
START_SECONDS = 60.0  # a deadline, not a wait: a start takes about one second
STOP_SECONDS = 30.0


def token(letter: str) -> str:
    """A made-up API token (app.identity.new_token: 43 characters after the prefix)."""
    return "lodgr_" + letter * 40 + "123"


@dataclass(frozen=True)
class Asked:
    """One request, sent exactly as written, and the identifiers in it."""

    case: str
    target: str
    identifiers: tuple[str, ...] = ()
    method: str = "GET"
    body: dict[str, object] | None = None
    headers: Mapping[str, str] = field(default_factory=dict)


def _address(case: str, rest: str, identifier: str, **headers: str) -> Asked:
    return Asked(case, f"/api/clients/{case}{rest}", (identifier,), headers=headers)


WEBSOCKET = {
    "Connection": "Upgrade",
    "Upgrade": "websocket",
    "Sec-WebSocket-Version": "13",
    "Sec-WebSocket-Key": "AAAAAAAAAAAAAAAAAAAAAA==",
}
ADDRESSES = [
    _address("query", "/documents?q=ZZZPA1001Q", "ZZZPA1001Q"),
    _address("path", "/ZZZPB1002Q", "ZZZPB1002Q"),
    _address("after-encoded-text", "/documents?q=PAN%3AZZZPC1003Q", "ZZZPC1003Q"),
    _address("encoded-letters", "/%5a%5A%5aPD1004Q", "ZZZPD1004Q"),
    _address("lower-case", "/zzzpe1005q", "ZZZPE1005Q"),
    _address("after-underscore", "/form16_ZZZPW1019Q.pdf", "ZZZPW1019Q"),
    _address("after-line-break", "/note%0Aforged-line%20ZZZPF1006Q", "ZZZPF1006Q"),
    _address("aadhaar", "/2345%206789%200130", "2345 6789 0130"),
    _address("tfn", "/documents?q=876+543+202", "876 543 202"),
    _address("bank-account", "/documents?q=A%2Fc%20No.%20001234567801", "001234567801"),
    _address("token", f"/documents?token={token('a')}", token("a")),
    _address("websocket", "/live?q=ZZZPG1007Q", "ZZZPG1007Q", **WEBSOCKET),
]

# No identifier in them. The second holds nine digits that would pass for a TFN if they stood alone.
ORDINARY = [
    Asked("health", "/healthz"),
    Asked("id", "/api/returns/f876543229c04e6c9d3f1a2b3c4d5e6f"),
]


def _task(case: str, body: dict[str, object], *identifiers: str) -> Asked:
    return Asked(case, "/api/tasks", identifiers, "POST", body, {"X-Lodgr-Tenant": FIRM})


DATABASE_FAILS = "database-fails"
REQUESTS = [
    _task(
        DATABASE_FAILS,
        {
            "task_type": "digest.requested",
            "payload": {"client_id": "ZZZPH1008Q 2345 6789 0148 876 543 237 A/c 001234567802"},
        },
        "ZZZPH1008Q",
        "2345 6789 0148",
        "876 543 237",
        "001234567802",
    ),
    _task("refused-as-invalid", {"note": "PAN ZZZPJ1009Q"}, "ZZZPJ1009Q"),
    Asked("sign-in", "/api/me", (token("b"),), headers={"Authorization": f"Bearer {token('b')}"}),
]


def _probe(name: str, quoted: str, *identifiers: str) -> Asked:
    return Asked(name, f"/probe/{name}", identifiers, "POST", {"text": quoted})


PROBES = [
    _probe(
        "in_message",
        f"PAN ZZZPK1010Q Aadhaar 2345 6789 0153 TFN 876 543 245 A/c No. 001234567803 {token('c')}",
        "ZZZPK1010Q",
        "2345 6789 0153",
        "876 543 245",
        "001234567803",
        token("c"),
    ),
    _probe("in_cause", "PAN ZZZPL1011Q", "ZZZPL1011Q"),
    _probe("in_group_note", "PAN ZZZPM1012Q", "ZZZPM1012Q"),
    _probe("in_quoted_data", "PAN\nZZZPN1013Q\nAadhaar\t2345 6789 0169", "ZZZPN1013Q", "2345 6789 0169"),
    _probe("in_locals", "PAN ZZZPQ1014Q", "ZZZPQ1014Q"),
    _probe("in_warning", "PAN ZZZPR1015Q", "ZZZPR1015Q"),
    _probe("in_library_line", "PAN ZZZPS1016Q", "ZZZPS1016Q"),
]

# What the log must still say of each: the kind of error, and where in the code it was raised.
APP_CODE = r"app/[\w/]+\.py[^\n\d]+\d+"


def _raised_in(probe: str) -> str:
    return rf"log_probe\.py[^\n\d]+\d+[^\n\d]+{probe}\b"


SAID = {
    DATABASE_FAILS: ["(Operational|Programming)Error", APP_CODE],
    "in_message": ["QuotedInMessage", _raised_in("in_message")],
    "in_cause": ["QuotedInCause", "RaisedFromCause", _raised_in("in_cause")],
    "in_group_note": ["ExceptionGroup", "QuotedInGroup", _raised_in("in_group_note")],
    "in_quoted_data": ["QuotedAsData", _raised_in("in_quoted_data")],
    "in_locals": ["HeldInLocals", _raised_in("in_locals")],
    "in_warning": [r"log_probe\.py[^\n\d]+\d+[^\n\d]+UserWarning"],
    "in_library_line": [r"somelibrary\.parser"],
}


# -- reading a log ---------------------------------------------------------------------------------


def _squashed(text_: str) -> str:
    """Letters and digits only, line by line, with percent-encoding undone: one spelling per number."""
    return re.sub(r"[^0-9A-Z\n]", "", unquote_plus(unquote_plus(text_)).upper())


def leaks(log: str, identifiers: tuple[str, ...]) -> list[str]:
    squashed = _squashed(log)
    return [i for i in identifiers if _squashed(i) in squashed]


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


def _new_database(settings: Settings, then: str | None = None) -> None:
    """An empty database with the firm, and ``then`` one statement more."""
    empty_database(settings.database_url)
    engine = make_engine(settings.database_url)
    try:
        with Session(engine) as session, session.begin():
            session.add(Tenant(id=FIRM, name="Canary firm"))
        if then is not None:
            with engine.begin() as conn:
                conn.execute(text(then))
    finally:
        engine.dispose()


# -- the server ------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def served(tmp_path_factory: pytest.TempPathFactory) -> Served:
    """``python -m app serve``, nothing added. A column of ``clients`` has another name, as when an
    upgrade missed a migration: a request that looks a client up fails, whoever sends it."""
    directory = tmp_path_factory.mktemp("serve")
    settings = make_settings(directory)
    _new_database(settings, "ALTER TABLE clients RENAME COLUMN name TO former_name")
    return serve(SERVE, settings, directory, [*ORDINARY, *ADDRESSES, *REQUESTS])


@pytest.fixture(scope="module")
def probed(tmp_path_factory: pytest.TempPathFactory) -> Served:
    """The same command with the routes of tests/log_probe.py."""
    directory = tmp_path_factory.mktemp("probe")
    settings = make_settings(directory)
    _new_database(settings)
    return serve(SERVE_WITH_PROBES, settings, directory, PROBES)


@pytest.mark.parametrize("asked", ADDRESSES, ids=lambda a: a.case)
def test_identifiers_in_an_address_never_reach_the_log(served: Served, asked: Asked) -> None:
    """Source: CLAUDE.md "Data protection" and "Canary tests"; for the token, "API tokens (human
    decision, 2026-12-02)". Rule 1 and 2: an identifier in the path or the query of a request, sent
    without any login, is nowhere in the output, however the address spells it."""
    assert leaks(served.log, asked.identifiers) == []


@pytest.mark.parametrize("asked", REQUESTS, ids=lambda a: a.case)
def test_identifiers_in_a_request_never_reach_the_log(served: Served, asked: Asked) -> None:
    """Source: CLAUDE.md "Data protection", "Canary tests" and "API tokens". Rule 1, with nothing added
    to the product: a request whose statement the database fails (the error quotes the statement's
    parameters), a body refused as invalid, and a token in the Authorization header."""
    assert leaks(served.log, asked.identifiers) == []


@pytest.mark.parametrize("asked", PROBES, ids=lambda a: a.case)
def test_identifiers_in_an_unexpected_error_never_reach_the_log(probed: Served, asked: Asked) -> None:
    """Source: CLAUDE.md "Data protection" and "Canary tests". Rule 1 and 2 for any error, wherever it
    quotes the identifier: its text, its cause, a note on one of a group, quoted data; a local variable
    (not logged today, and not to be); and what a library says in a warning or a log line."""
    assert leaks(probed.log, asked.identifiers) == []


def test_every_request_still_has_a_line_with_its_path_and_status(served: Served) -> None:
    """Source: ISS-0068 (a log is kept and read) and the access log as it is. Rule 3: whatever is done
    about the identifier, the line keeps the method, the path up to it and the status sent."""
    missing = [
        a.case
        for a in ADDRESSES
        if not re.search(
            rf"\b(GET|WebSocket) /api/clients/{a.case}\b.*\b{served.answers[a.case]}\b", served.log
        )
    ]
    assert missing == []


def test_a_request_without_identifiers_is_logged_as_before(served: Served) -> None:
    """Source: the access log as it is, and app/masking.py ("keep ordinary amounts readable"). Rule 3:
    caller, method, path, protocol and status, unchanged; an id is not taken for a number in it."""
    missing = [
        a.case
        for a in ORDINARY
        if not re.search(
            rf'127\.0\.0\.1:\d+ - "GET {a.target} HTTP/1\.1" {served.answers[a.case]}\b', served.log
        )
    ]
    assert missing == []


def test_a_request_cannot_write_a_line_of_its_own(served: Served) -> None:
    """Source: https://cwe.mitre.org/data/definitions/117.html (output neutralization for logs), and the
    access log as it is. Rule 3, one line per request: a line break in an address stays encoded, also
    where the address is decoded to find the identifier after it."""
    lines = [line for line in served.log.splitlines() if "forged-line" in line]
    assert [line for line in lines if "/api/clients/after-line-break" not in line] == []


def test_an_unexpected_error_is_still_logged_with_its_kind_and_place(served: Served, probed: Served) -> None:
    """Source: ISS-0068 and the log as it is. Rule 3: the class of the error (and of its cause) and the
    file and line that raised it are there for each, and so are a library's warning and log line."""
    assert served.answers[DATABASE_FAILS] == 500
    assert {c: s for c, s in probed.answers.items() if s != 500} == {
        "in_warning": 200,
        "in_library_line": 200,
    }
    logs = {c: served.log if c == DATABASE_FAILS else probed.log for c in SAID}
    unsaid = {c: [s for s in said if not re.search(s, logs[c])] for c, said in SAID.items()}
    assert {c: said for c, said in unsaid.items() if said} == {}


def test_logging_itself_never_fails(served: Served, probed: Served) -> None:
    """Source: https://docs.python.org/3/library/logging.html (Handler.handleError). Rule 3: a record that
    cannot be formatted is lost, and Python prints a traceback of its own in its place, unmasked, with the
    error the request was being answered for."""
    assert "Logging error" not in served.log + probed.log


# -- the worker ------------------------------------------------------------------------------------

FAILED = r"task \w+ \(document\.received\) failed"
FAILURES = {
    # The first failure is recorded; the second is not, and that ends the process.
    "recorded": ("ZZZPT1017Q", [FAILED]),
    "not-recorded": ("ZZZPV1018Q", ["IntegrityError", APP_CODE]),
}


@pytest.fixture(scope="module")
def worked(tmp_path_factory: pytest.TempPathFactory) -> str:
    """The output of ``python -m app worker`` with an agent that fails on every document, quoting its file
    name, and a database that takes one failed task and refuses the next."""
    directory = tmp_path_factory.mktemp("worker")
    settings = make_settings(directory)
    _new_database(settings, "CREATE UNIQUE INDEX one_failure ON tasks (tenant_id) WHERE error IS NOT NULL")
    with TestClient(create_app(settings)) as api:
        h = Harness(api=api, settings=settings)
        h.seed_client(FIRM, "canary-client", "Canary client", "in", None)
        for pan, _ in FAILURES.values():
            document = {
                "client_id": "canary-client",
                "source": "email",
                "filename": f"form16 {pan}.pdf",
                "content_type": "application/pdf",
                "sha256": "a" * 64,
            }
            queued = h.submit(FIRM, "document.received", document)
            assert queued.status_code == 202, queued.text
    h.factory.kw["bind"].dispose()
    with running(WORK_WITH_PROBES, settings, directory) as worker:
        worker.wait_until(lambda: worker.ended or "IntegrityError" in worker.log(), "second failure")
        worker.stop()
        return worker.log()


@pytest.mark.parametrize("failure", FAILURES)
def test_identifiers_never_reach_the_output_of_the_worker(worked: str, failure: str) -> None:
    """Source: CLAUDE.md "Data protection" and "Canary tests". The rule for ``python -m app worker``: an
    agent's error that quotes a PAN is logged without it, and so is the error that follows when the
    database refuses to record the first one: Python prints the one with the other. Both are still said."""
    pan, said = FAILURES[failure]
    assert [s for s in said if not re.search(s, worked)] == []
    assert "Logging error" not in worked
    assert leaks(worked, (pan,)) == []
