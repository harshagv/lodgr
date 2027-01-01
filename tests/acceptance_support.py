"""Shared helpers for Team 1's acceptance suite (fixtures live in conftest.py).

Everything here drives the product through its public entry points (tests/README.md): the HTTP API
from ``app.api.create_app``, the worker ``app.orchestrator.Orchestrator(...).run_once()`` and the
simulators from ``sim.server.create_sim_app`` served on a loopback port.

One exception, because M0 has no API for it: firms (tenants) and bare client rows are inserted with
the ORM models from ``app.models``, exactly as the demo seed does. Everything a test asserts on,
including client profiles, goes through the API. A second, narrower exception:
``Harness.store_profile_row`` writes a ``client_profiles`` row directly, only to model a profile
already stored that the PUT would now refuse (ISS-0043); no API can create such a row. A third:
``upgraded_from_before_iss_0081``, ``..._0066``, ``..._0065`` and ``..._0106`` drop the tables an older installation does not have; no API can
make a result look as if older code had made it.

Tests never read ``sim/data``; each one starts the simulator against a dataset under
``tests/golden/<dataset-id>/sim``.

Databases (CLAUDE.md "Conventions decided at M0", Databases; ISS-0037): by default every test runs
on its own SQLite file in its tmp_path. With ``LODGR_TEST_DATABASE_URL`` set (CI's PostgreSQL
acceptance job), every test runs on that database instead, starting from empty tables
(``empty_database``), and reads it back only through SQLAlchemy (``read_only_connection``).
"""

from __future__ import annotations

import json
import os
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.engine import make_url

from app.config import Settings, load_settings
from app.db import Base, init_db, make_engine
from app.models import Client, ClientProfile, Tenant
from app.orchestrator import Orchestrator
from sim.server import create_sim_app

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = ROOT / "tests" / "golden"
# Nothing listens on the discard port; tests that need the simulator start their own.
NO_SIMULATOR = "http://127.0.0.1:9"


def golden(dataset_id: str) -> Path:
    path = GOLDEN / dataset_id
    assert path.is_dir(), f"golden dataset {dataset_id} is missing"
    return path


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


# -- the database under test ----------------------------------------------------------------------

# Set (e.g. postgresql+psycopg://lodgr@localhost:5432/lodgr_test) to run the suite on that database.
SHARED_DATABASE_ENV = "LODGR_TEST_DATABASE_URL"


def shared_database_url() -> str | None:
    """The database every test runs on when ``LODGR_TEST_DATABASE_URL`` is set, else None (each
    test then has its own SQLite file in its tmp_path)."""
    return os.environ.get(SHARED_DATABASE_ENV, "").strip() or None


def is_sqlite(database_url: str) -> bool:
    return make_url(database_url).get_backend_name() == "sqlite"


# What makes up the current schema of a PostgreSQL database, one line for each part. Not the rows, and not where a
# sequence is: TRUNCATE ... RESTART IDENTITY puts that right.
_SHAPE = """
    SELECT format('relation %s %s', relkind, relname) FROM pg_class WHERE relnamespace = current_schema()::regnamespace
    UNION ALL
    SELECT format('column %s %s %s %s not null %s identity %s default %s', attrelid::regclass, attnum, attname,
                  format_type(atttypid, atttypmod), attnotnull, attidentity, pg_get_expr(adbin, adrelid))
      FROM pg_attribute JOIN pg_class ON pg_class.oid = attrelid
      LEFT JOIN pg_attrdef ON adrelid = attrelid AND adnum = attnum
     WHERE relnamespace = current_schema()::regnamespace AND attnum > 0
    UNION ALL
    SELECT format('constraint %s %s %s valid %s', conrelid::regclass, conname, pg_get_constraintdef(oid), convalidated)
      FROM pg_constraint WHERE connamespace = current_schema()::regnamespace
    UNION ALL
    SELECT format('index %s', pg_get_indexdef(indexrelid)) FROM pg_index JOIN pg_class ON pg_class.oid = indexrelid
     WHERE relnamespace = current_schema()::regnamespace
    UNION ALL
    SELECT format('trigger %s %s', pg_get_triggerdef(pg_trigger.oid), tgenabled)
      FROM pg_trigger JOIN pg_class ON pg_class.oid = tgrelid WHERE relnamespace = current_schema()::regnamespace AND NOT tgisinternal
    UNION ALL
    SELECT format('function %s', pg_get_functiondef(oid)) FROM pg_proc
     WHERE pronamespace = current_schema()::regnamespace AND prokind IN ('f', 'p')
"""

# The PostgreSQL databases whose tables this process created, with their shape right after that.
_created_here: dict[str, list[str]] = {}


def _shape(conn: Connection) -> list[str]:
    return sorted(conn.execute(text(_SHAPE)).scalars())


def empty_database(database_url: str) -> None:
    """An empty database with the schema of ``app.db.init_db``. A shared database outlives each test's tmp_path, so
    every test that builds an app on it starts from here (conftest.py ``harness_factory``).

    Everything is dropped and the tables are created again: on PostgreSQL the whole schema, as another branch may have left
    tables there that this one does not know, and they may point at ours. That is needed only the first time, and after a
    test that changed the schema itself (a column renamed, a guard switched off): as long as the schema is the one that this
    process created, down to the last trigger, the tables are only emptied and their sequences started again, which is three
    times as fast (ISS-0097)."""
    engine = make_engine(database_url)
    try:
        with engine.begin() as conn:
            if conn.dialect.name == "postgresql":
                # A connection left idle in a transaction by an earlier test would block DROP TABLE
                # for ever; fail loudly instead.
                conn.execute(text("SET LOCAL lock_timeout = '30s'"))
                if _created_here.get(database_url) == _shape(conn):
                    tables = ", ".join(Base.metadata.tables)
                    conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY"))
                    return
                schema = conn.execute(text("SELECT quote_ident(current_schema())")).scalar_one()
                conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
                conn.execute(text(f"CREATE SCHEMA {schema}"))
            else:
                Base.metadata.drop_all(conn)
        init_db(engine)
        with engine.begin() as conn:
            if conn.dialect.name == "postgresql":
                _created_here[database_url] = _shape(conn)
    finally:
        engine.dispose()


# The tables of main 94551f5, the last code that kept no record of the computation that made a result (ISS-0081).
TABLES_BEFORE_ISS_0081 = frozenset(
    [
        "api_tokens",
        "audit_events",
        "client_profiles",
        "clients",
        "document_withdrawals",
        "documents",
        "membership_holders",
        "return_approval_invalidations",
        "return_approvals",
        "return_documents_used",
        "return_dry_runs",
        "return_exports",
        "return_preparers",
        "return_reopenings",
        "return_versions",
        "returns",
        "task_documents_used",
        "task_requesters",
        "tasks",
        "tenants",
        "user_memberships",
        "users",
    ]
)


# The tables of main 6597eb0, the last code that kept what a return lacks only with the first of equal versions (ISS-0066).
TABLES_BEFORE_ISS_0066 = TABLES_BEFORE_ISS_0081 | {"return_computations", "task_computations"}
# The tables of main dc8eff5, the last code that did not keep which figures a document was only a reason for (ISS-0065).
TABLES_BEFORE_ISS_0065 = TABLES_BEFORE_ISS_0066 | {"return_missing"}
# The tables of main 3321aff, the last code that kept no note with a return (ISS-0106).
TABLES_BEFORE_ISS_0106 = TABLES_BEFORE_ISS_0065 | {"return_figure_documents"}
# The tables of main 8b0525d, the last code that did not list the files that came after a draft
# (tests/scenarios/test_documents_after_the_draft.py).
TABLES_BEFORE_LATER_DOCUMENTS = TABLES_BEFORE_ISS_0106 | {"return_notes"}


def _without_tables_added_since(h: Harness, tables: frozenset[str]) -> int:
    """Make the database what an installation with only ``tables`` has once this code has started on it: every table
    added since is dropped, with what it holds, and created again, empty, as a start does (``app.db.init_db``). How
    many there are.

    Why the database is touched: every result a test can make is made by the code under test, so none can lack
    the record. Dropping what is new needs no knowledge of how the record is kept, only that it is in a table
    of its own, which it has to be: ``init_db`` creates missing tables, not missing columns."""
    newer = [t for name, t in Base.metadata.tables.items() if name not in tables]
    engine = make_engine(h.settings.database_url)
    try:
        with engine.begin() as conn:
            if conn.dialect.name == "postgresql":
                conn.execute(text("SET LOCAL lock_timeout = '30s'"))
            Base.metadata.drop_all(conn, tables=newer)
        init_db(engine)
    finally:
        engine.dispose()
    return len(newer)


def upgraded_from_before_iss_0081(h: Harness) -> None:
    """Results made until now have no record of the computation that made them."""
    dropped = _without_tables_added_since(h, TABLES_BEFORE_ISS_0081)
    assert dropped, "the record of the computation that made a result needs a table of its own (ISS-0081)"


def upgraded_from_before_iss_0066(h: Harness) -> None:
    """Returns drafted until now have no record of what they lack but the one of main 6597eb0."""
    _without_tables_added_since(h, TABLES_BEFORE_ISS_0066)


def upgraded_from_before_iss_0065(h: Harness) -> None:
    """Returns drafted until now have no record of the figures each document gave or was only a reason for."""
    _without_tables_added_since(h, TABLES_BEFORE_ISS_0065)


def upgraded_from_before_iss_0106(h: Harness) -> None:
    """Returns drafted until now have no record of what their draft noted."""
    dropped = _without_tables_added_since(h, TABLES_BEFORE_ISS_0106)
    assert dropped, "what a draft noted needs a table of its own (ISS-0106)"


def upgraded_from_before_later_documents(h: Harness) -> None:
    """Returns drafted until now have no record of the files their draft was told of."""
    dropped = _without_tables_added_since(h, TABLES_BEFORE_LATER_DOCUMENTS)
    assert dropped, "which files a draft was told of needs a table of its own (later_documents)"


def upgraded_from_before_made_from(h: Harness) -> None:
    """Returns drafted until now have no record of the files that they were made from (ISS-0126)."""
    dropped = _without_tables_added_since(h, TABLES_BEFORE_LATER_DOCUMENTS)
    assert dropped, "which files a draft was made from needs a table of its own (ISS-0126)"


def without_tables_since_iss_0096(h: Harness) -> None:
    """Exports made until now have nothing about them but what main 3321aff kept: should their anchors be in a table of
    their own, it is empty (ISS-0096)."""
    _without_tables_added_since(h, TABLES_BEFORE_ISS_0106)


@contextmanager
def read_only_connection(database_url: str) -> Iterator[Connection]:
    """A read-only SQLAlchemy connection to the database under test, separate from the app's own
    engine, as a reviewer reading the database would have: SQLite opened with ``mode=ro``,
    PostgreSQL in a READ ONLY transaction."""
    url = make_url(database_url)
    if url.get_backend_name() == "sqlite":
        engine = create_engine(f"sqlite:///file:{url.database}?mode=ro&uri=true")
        options: dict[str, Any] = {}
    else:
        engine = create_engine(url)
        options = {"postgresql_readonly": True}
    try:
        with engine.connect().execution_options(**options) as conn:
            yield conn
    finally:
        engine.dispose()


def make_settings(tmp_path: Path, **env: str) -> Settings:
    values = {
        "LODGR_MODE": "test",
        "DATABASE_URL": shared_database_url() or f"sqlite:///{tmp_path / 'lodgr.db'}",
        "LODGR_PACKS_DIR": str(ROOT / "packs"),
        "LODGR_SIM_URL": NO_SIMULATOR,
        "LODGR_MODEL_PROVIDER": "recorded",
        "LODGR_MODEL_FIXTURES": str(ROOT / "tests" / "fixtures" / "model"),
        # M2 document store (interface: tests/scenarios/in/test_intake_in.py). Kept inside the
        # test's tmp_path so no test writes client documents into the repository.
        "LODGR_DOCUMENTS_DIR": str(tmp_path / "documents"),
    }
    values.update(env)
    return load_settings(values)


@dataclass
class Harness:
    """A running app (TestClient) plus helpers to seed firms, queue tasks and run the worker."""

    api: TestClient
    settings: Settings

    @property
    def factory(self) -> Any:
        return self.api.app.state.factory  # type: ignore[attr-defined]

    # -- seeding (ORM; no API exists for firms or bare client rows at M0) ------------------------

    def seed_tenant(self, tenant_id: str, name: str) -> None:
        with self.factory.begin() as s:
            if s.get(Tenant, tenant_id) is None:
                s.add(Tenant(id=tenant_id, name=name))

    def seed_client(
        self, tenant_id: str, client_id: str, name: str, jurisdiction: str, registration_id: str | None
    ) -> None:
        with self.factory.begin() as s:
            s.add(
                Client(
                    id=client_id,
                    tenant_id=tenant_id,
                    name=name,
                    jurisdiction=jurisdiction,
                    registration_id=registration_id,
                )
            )

    def seed_dataset(self, dataset: dict[str, Any]) -> str:
        """Seed the firm and client rows of a golden ``clients.json``; return the firm id."""
        tenant = dataset["tenant"]
        self.seed_tenant(tenant["id"], tenant["name"])
        for c in dataset["clients"]:
            self.seed_client(tenant["id"], c["id"], c["name"], c["jurisdiction"], c.get("registration_id"))
        return str(tenant["id"])

    def store_profile_row(self, tenant_id: str, client_id: str, facts: dict[str, Any]) -> None:
        """Write a client's ``client_profiles`` row (``app.models.ClientProfile``) directly, replacing
        any existing one, bypassing ``PUT /api/clients/{id}/profile`` and its type check.

        Only for profiles the API can no longer create: a row stored before the ISS-0022 check
        (2d7f898), or one whose key a later pack version compares with another type (ISS-0043).
        Everything else seeds profiles through ``put_profile``.
        """
        with self.factory.begin() as s:
            row = s.get(ClientProfile, client_id)
            if row is None:
                s.add(ClientProfile(client_id=client_id, tenant_id=tenant_id, facts=facts))
            else:
                row.tenant_id, row.facts = tenant_id, facts

    # -- API ---------------------------------------------------------------------------------

    @staticmethod
    def headers(tenant_id: str) -> dict[str, str]:
        return {"X-Lodgr-Tenant": tenant_id}

    def put_profile(self, tenant_id: str, client_id: str, profile: dict[str, Any]) -> httpx.Response:
        """Interface: ``PUT /api/clients/{client_id}/profile`` with body ``{"profile": {...}}``.

        Stores the client's compliance profile (the facts rule ``applies_if`` conditions read) for
        the calling firm and returns 200 with ``{"client_id": ..., "profile": {...}}``. A client
        that does not exist or belongs to another firm is 404.
        """
        return self.api.put(
            f"/api/clients/{client_id}/profile", headers=self.headers(tenant_id), json={"profile": profile}
        )

    def apply_profiles(self, tenant_id: str, dataset: dict[str, Any]) -> None:
        for c in dataset["clients"]:
            if c.get("profile") is None:
                continue
            r = self.put_profile(tenant_id, c["id"], c["profile"])
            assert r.status_code == 200, (
                f"PUT /api/clients/{c['id']}/profile -> {r.status_code}: the client-profile endpoint "
                f"is needed to record the facts rules depend on. Body: {r.text[:300]}"
            )

    def submit(self, tenant_id: str, task_type: str, payload: dict[str, Any]) -> httpx.Response:
        return self.api.post(
            "/api/tasks", headers=self.headers(tenant_id), json={"task_type": task_type, "payload": payload}
        )

    def drain(self, limit: int = 200) -> list[str]:
        """Run the worker until the queue has nothing runnable now; return the task ids processed."""
        worker = Orchestrator(self.factory, self.settings, worker_id="acceptance-worker")
        done: list[str] = []
        for _ in range(limit):
            task_id = worker.run_once()
            if task_id is None:
                break
            done.append(task_id)
        return done

    def task(self, tenant_id: str, task_id: str) -> dict[str, Any]:
        r = self.api.get(f"/api/tasks/{task_id}", headers=self.headers(tenant_id))
        assert r.status_code == 200, r.text
        body: dict[str, Any] = r.json()
        return body

    def run_task(self, tenant_id: str, task_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Queue one task, run the worker, return the finished task (asserting it completed)."""
        r = self.submit(tenant_id, task_type, payload)
        assert r.status_code == 202, f"{task_type} was not accepted: {r.status_code} {r.text[:300]}"
        task_id = r.json()["id"]
        self.drain()
        task = self.task(tenant_id, task_id)
        assert task["status"] == "done", (
            f"{task_type} task did not complete: {task['status']} {task['error']}"
        )
        return task


# -- simulators on a loopback port --------------------------------------------------------------


class SimServer:
    """``sim.server.create_sim_app(data_dir)`` served by uvicorn on 127.0.0.1:<free port>."""

    def __init__(self, data_dir: Path) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self.port: int = self._sock.getsockname()[1]
        config = uvicorn.Config(create_sim_app(data_dir), log_level="warning", lifespan="off")
        self._server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self._server.run, kwargs={"sockets": [self._sock]}, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> None:
        self.thread.start()
        deadline = time.monotonic() + 15
        while not self._server.started:
            if time.monotonic() > deadline or not self.thread.is_alive():
                raise RuntimeError("simulator did not start")
            time.sleep(0.02)

    def stop(self) -> None:
        """Tell it to stop, and do not wait the up to 0.2 s until it has: each has a port of its own, so nothing that
        comes after meets it. :func:`join_simulators` waits for all of them, at the end of the session (ISS-0097)."""
        self._server.should_exit = True
        _stopping.append(self)

    def join(self) -> None:
        self.thread.join(timeout=15)
        self._sock.close()


_stopping: list[SimServer] = []


def join_simulators() -> None:
    """Wait until every simulator that was told to stop has."""
    while _stopping:
        _stopping.pop().join()


# -- calendar and digest helpers ----------------------------------------------------------------

CALENDAR_KEYS = ("due_date", "rule_id", "form", "period", "status")
DIGEST_KEYS = ("due_date", "client_id", "rule_id", "form", "period", "status")


def project(entry: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    """Keep only ``keys`` (a missing key shows up as ``"<absent>"`` so the diff is readable)."""
    return {k: entry.get(k, "<absent>") for k in keys}


def expected_files(dataset_id: str, pattern: str) -> list[str]:
    """Names of a dataset's expected files matching ``pattern`` (resolved at collection time)."""
    return sorted(p.name for p in (GOLDEN / dataset_id / "expected").glob(pattern))


def seed_golden_firm(h: Harness, dataset_id: str) -> tuple[str, dict[str, Any]]:
    """Seed a golden ``clients.json`` and record every client profile through the API."""
    dataset: dict[str, Any] = load_json(golden(dataset_id) / "clients.json")
    tenant_id = h.seed_dataset(dataset)
    h.apply_profiles(tenant_id, dataset)
    return tenant_id, dataset


def build_calendar(
    h: Harness, tenant_id: str, client_id: str, as_of: str, horizon_days: int
) -> dict[str, Any]:
    payload = {"client_id": client_id, "as_of": as_of, "horizon_days": horizon_days}
    return h.run_task(tenant_id, "calendar.build_requested", payload)


def calendar_entries(task: dict[str, Any]) -> list[dict[str, Any]]:
    result = task["result"] or {}
    entries = result.get("data", {}).get("calendar")
    assert isinstance(entries, list), (
        f"result.data.calendar must be a list of entries; got outcome={task['outcome']!r}, "
        f"summary={task['summary']!r}"
    )
    return entries


def check_calendar_against_golden(h: Harness, dataset_id: str, expected_name: str) -> None:
    tenant_id, _ = seed_golden_firm(h, dataset_id)
    expected = load_json(golden(dataset_id) / "expected" / expected_name)
    task = build_calendar(h, tenant_id, expected["client_id"], expected["as_of"], expected["horizon_days"])
    assert task["outcome"] == expected["outcome"], f"summary: {task['summary']}"
    prefix = expected.get("rule_id_prefix", "")
    actual = [
        project(e, CALENDAR_KEYS)
        for e in calendar_entries(task)
        if str(e.get("rule_id", "")).startswith(prefix)
    ]
    assert actual == expected["calendar"]
    missing = (task["result"] or {}).get("missing", [])
    for item in expected.get("missing_includes", []):
        assert item in missing, f"{item!r} must be reported in result.missing, got {missing!r}"


def check_digest_against_golden(
    h: Harness, dataset_id: str, expected_name: str, other_profile: dict[str, Any]
) -> None:
    """Run ``digest.requested`` for the golden firm while a second firm has an overdue client."""
    tenant_id, _ = seed_golden_firm(h, dataset_id)
    expected = load_json(golden(dataset_id) / "expected" / expected_name)
    h.seed_tenant("firm-other", "Another firm on the same deployment")
    jurisdiction = dataset_id.split("-", 1)[0]
    h.seed_client("firm-other", "other-firm-client", "Other firm's client", jurisdiction, None)
    r = h.put_profile("firm-other", "other-firm-client", other_profile)
    assert r.status_code == 200, f"PUT profile for the other firm's client -> {r.status_code}"

    task = h.run_task(tenant_id, "digest.requested", {"as_of": expected["as_of"]})
    result = task["result"] or {}
    urgent = result.get("data", {}).get("urgent")
    assert isinstance(urgent, list), f"result.data.urgent must be a list; summary: {task['summary']}"
    assert [project(e, DIGEST_KEYS) for e in urgent] == expected["urgent"]
    assert all(e.get("client_id") != "other-firm-client" for e in urgent)
    missing = result.get("missing", [])
    for client_id in expected["missing_mentions"]:
        assert any(client_id in m for m in missing), (
            f"{client_id} must be named in result.missing: {missing!r}"
        )
    assert task["outcome"] == "unknown", "clients with missing facts make the digest outcome unknown"
