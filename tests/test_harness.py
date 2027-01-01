"""What the harness does to be quick must not let one test see another (ISS-0097).

Source: ISS-0097; CLAUDE.md "Conventions decided at M0" (Databases) and ISS-0037 (the acceptance suite on PostgreSQL). That the
app runs on the database it was given is in tests/scenarios/test_harness_database.py.
"""

from __future__ import annotations

import socket
from typing import Any

import pytest
from sqlalchemy import Engine, create_engine, inspect, text

from tests.acceptance_support import (
    Harness,
    SimServer,
    empty_database,
    golden,
    is_sqlite,
    join_simulators,
)

RENAMED = "ALTER TABLE clients RENAME COLUMN name TO former_name"
ADDED = "ALTER TABLE clients ADD COLUMN nickname VARCHAR(20)"
DROPPED = "DROP TABLE return_missing"
INDEXED = "CREATE INDEX of_a_test ON clients (name)"
# What a test may do to the schema, on both databases and on PostgreSQL alone.
CHANGES = {"column-renamed": RENAMED, "column-added": ADDED, "table-dropped": DROPPED, "index-added": INDEXED}
ON_POSTGRESQL = {
    "guard-switched-off": "ALTER TABLE audit_events DISABLE TRIGGER USER",
    "guard-dropped": "DROP TRIGGER audit_events_append_only ON audit_events",
    "guard-does-nothing": """CREATE OR REPLACE FUNCTION lodgr_audit_append_only() RETURNS trigger
        AS $$ BEGIN RETURN OLD; END; $$ LANGUAGE plpgsql""",
    "constraint-dropped": "ALTER TABLE clients DROP CONSTRAINT clients_tenant_id_fkey",
    "column-may-be-null": "ALTER TABLE clients ALTER COLUMN name DROP NOT NULL",
    "column-wider": "ALTER TABLE clients ALTER COLUMN name TYPE VARCHAR(999)",
    "table-of-another-branch": "CREATE TABLE of_another_branch (client_id VARCHAR(64) REFERENCES clients (id))",
}


def _schema(engine: Engine) -> dict[str, Any]:
    """The schema as SQLAlchemy reads it, for each table."""
    seen = inspect(engine)
    return {
        table: (
            [(c["name"], str(c["type"]), c["nullable"], c["default"]) for c in seen.get_columns(table)],
            sorted(str(i) for i in seen.get_indexes(table)),
            sorted(str(k) for k in seen.get_foreign_keys(table)),
        )
        for table in seen.get_table_names()
    }


def _seed_and_log(h: Harness) -> None:
    """A firm, a client and an audit event."""
    h.seed_tenant("firm-harness", "Harness firm (synthetic)")
    h.seed_client("firm-harness", "harness-client", "Harness client", "in", None)
    assert h.put_profile("firm-harness", "harness-client", {"gst_registered": True}).status_code == 200


def _first_event(engine: Engine) -> int:
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM audit_events")).scalar_one() == 1
        return int(conn.execute(text("SELECT seq FROM audit_events")).scalar_one())


def test_a_database_whose_shape_a_test_changed_is_made_anew(harness: Harness) -> None:
    """Source: ISS-0097, A.2 ("TRUNCATE keeps a changed table"). A test leaves rows, and the schema changed in one of several
    ways. The next one finds no row and the schema as it was; a test that changed nothing leaves the tables themselves in place.
    On PostgreSQL a database is shared, so there may also be a table of another branch that points at one of ours.
    Events are counted from 1 again, and the guard of the audit log refuses to change one."""
    url = harness.settings.database_url
    engine = create_engine(url)
    changes = CHANGES if is_sqlite(url) else CHANGES | ON_POSTGRESQL
    try:
        as_made = _schema(engine)
        _seed_and_log(harness)
        for name, change in {"nothing": "SELECT 1", **changes}.items():
            with engine.begin() as conn:
                conn.execute(text(change))
            engine.dispose()
            harness.factory.kw["bind"].dispose()
            empty_database(url)
            assert _schema(engine) == as_made, name
            with engine.connect() as conn:
                rows = {t: conn.execute(text(f"SELECT count(*) FROM {t}")).scalar_one() for t in as_made}  # noqa: S608
            assert {t: n for t, n in rows.items() if n} == {}, name
            _seed_and_log(harness)
            assert _first_event(engine) == 1, name
            with pytest.raises(Exception, match="append-only"), engine.begin() as conn:
                conn.execute(text("UPDATE audit_events SET actor = 'someone else'"))
        if not is_sqlite(url):
            made = text("SELECT oid FROM pg_class WHERE relname = 'audit_events'")
            with engine.connect() as conn:
                before = conn.execute(made).scalar_one()
            empty_database(url)
            with engine.connect() as conn:
                assert conn.execute(made).scalar_one() == before, "an unchanged schema is only emptied"
    finally:
        engine.dispose()


def test_a_test_does_not_wait_for_its_simulator_to_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    """Source: ISS-0097, A.1. ``stop()`` returns without waiting for the server's thread. At the end of the session all of them
    are waited for, and nothing answers at the port any more."""
    server = SimServer(golden("au-bas-2026q1") / "sim")
    server.start()
    with socket.create_connection(("127.0.0.1", server.port), timeout=5):
        pass

    def waits(timeout: float | None = None) -> None:
        raise AssertionError("stop() waits for the simulator's thread")

    with monkeypatch.context() as patched:
        patched.setattr(server.thread, "join", waits)
        server.stop()
    join_simulators()
    assert not server.thread.is_alive()
    with pytest.raises(OSError), socket.create_connection(("127.0.0.1", server.port), timeout=5):
        pass
