"""The acceptance harness runs on the database it is given, and its database readers see what the
app stored, on SQLite and on PostgreSQL.

Source: CLAUDE.md "Conventions decided at M0" (Databases: `make dev` and unit tests use SQLite;
`make up` and production use PostgreSQL) and issues/open/ISS-0037.yaml ("the acceptance suite ...
passes on PostgreSQL as it does on SQLite"; CI runs tests/ with LODGR_TEST_DATABASE_URL set).

These guard the harness, not the product: a PostgreSQL job that silently ran on SQLite, a test that
inherited the previous test's rows, or an at-rest reader that returned nothing (every "secret not in
database_bytes" canary would then pass vacuously) would each make the PostgreSQL results meaningless.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import make_url

from tests.acceptance_support import Harness, read_only_connection, shared_database_url
from tests.m3_support import audit_rows, database_bytes

TENANT = "firm-harness-db"
CLIENT = "harness-db-client"
NAME_MARKER = "ZZZ-HARNESS-TEXT-MARKER-4b7d"
FACT_MARKER = "ZZZ-HARNESS-JSON-MARKER-91c2"


def test_the_app_runs_on_the_database_the_run_was_given(harness: Harness, tmp_path: Path) -> None:
    """Source: CLAUDE.md "Conventions decided at M0" (Databases) and ISS-0037. With
    LODGR_TEST_DATABASE_URL set, the app under test is on exactly that database (so a PostgreSQL
    job really ran PostgreSQL); unset, on the test's own SQLite file in tmp_path. Either way the
    test starts from an empty database: no firm and no audit event before it seeds anything."""
    engine = harness.factory.kw["bind"]
    shared = shared_database_url()
    if shared is None:
        assert harness.settings.database_url == f"sqlite:///{tmp_path / 'lodgr.db'}"
        assert engine.dialect.name == "sqlite"
    else:
        assert harness.settings.database_url == shared
        assert engine.dialect.name == make_url(shared).get_backend_name()
    with read_only_connection(harness.settings.database_url) as conn:
        assert conn.dialect.name == engine.dialect.name
        assert conn.execute(text("SELECT count(*) FROM tenants")).scalar_one() == 0
    assert audit_rows(harness) == []


def test_the_database_readers_see_what_the_app_stored(harness: Harness) -> None:
    """Source: ISS-0037 (database_bytes and audit_rows on PostgreSQL). A firm name (a text column)
    and a client profile fact (a JSON column) written through the app appear in database_bytes,
    and the profile change's audit event appears in audit_rows, so the at-rest canaries that
    assert a secret is absent from them are not passing on an empty read."""
    harness.seed_tenant(TENANT, f"Harness firm {NAME_MARKER}")
    harness.seed_client(TENANT, CLIENT, "Harness client", "in", None)
    r = harness.put_profile(TENANT, CLIENT, {"harness_marker": FACT_MARKER})
    assert r.status_code == 200, r.text[:300]
    stored = database_bytes(harness)
    assert NAME_MARKER.encode() in stored
    assert FACT_MARKER.encode() in stored
    assert any(subject == CLIENT or CLIENT in data for _, _, subject, data in audit_rows(harness))
