"""Commit before answer (ISS-0052): a request's transaction has ended before its answer is sent.

Two writes are checked, on SQLite and on PostgreSQL: queueing a task (202) and revoking a token
(204). The app is wrapped, outside everything of its own, by a hook on the ASGI ``send`` that reads
the database from a connection of the test's own the moment the response starts: the write must
already be there. Before the fix the transaction committed only after the whole response had been
sent, so the hook saw nothing, every time (no sleeps, no race to win).

A commit that fails must be answered as the failure it is, with nothing stored. PostgreSQL refuses
the commit itself (a deferred constraint trigger, checked at COMMIT, on the table the write
changes); SQLite has no deferred triggers, so the app's engine refuses it (a ``commit`` event that
raises before the database commits). Before the fix both were answered 202 / 204.

The PostgreSQL cases run only with ``-m postgres`` and LODGR_TEST_DATABASE_URL set (CI's
postgres-queue job).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from conftest import make_settings
from fastapi import FastAPI
from fastapi.testclient import TestClient
from payloads import VALID_PAYLOADS
from sqlalchemy import Engine, create_engine, event, select, text
from sqlalchemy.orm import Session, sessionmaker
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import identity
from app.api import create_app
from app.config import Settings
from app.db import Base, init_db, make_engine, make_session_factory
from app.identity import MembershipBody, Role
from app.models import ApiToken, AuditEvent, Client, Task, Tenant

TASK = {"task_type": "reconcile.requested", "payload": VALID_PAYLOADS["reconcile.requested"]}
WRITES = ["queue_a_task", "revoke_a_token"]
DATABASES = ["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)]

# PostgreSQL: refuse, at COMMIT, a transaction that wrote to the table (test-only objects).
_REFUSE_FUNCTION = """CREATE OR REPLACE FUNCTION lodgr_test_refuse_commit() RETURNS trigger AS $$
    BEGIN RAISE EXCEPTION 'commit refused by the test'; END; $$ LANGUAGE plpgsql"""
_REFUSE_TRIGGER = """CREATE CONSTRAINT TRIGGER lodgr_test_refuse_commit AFTER INSERT OR UPDATE ON {table}
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION lodgr_test_refuse_commit()"""


@dataclass
class Db:
    name: str
    settings: Settings
    engine: Engine  # the test's own; the app has an engine (and a pool) of its own
    factory: sessionmaker[Session]
    reader: Engine  # reads only, and never takes SQLite's write lock (no BEGIN IMMEDIATE)


@pytest.fixture(params=DATABASES)
def db(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Db]:
    """firm-a with a-client, on a fresh SQLite file or on the scratch PostgreSQL database."""
    overrides = {"DATABASE_URL": request.getfixturevalue("pg_url")} if request.param == "postgres" else {}
    settings = make_settings(tmp_path, **overrides)
    engine = make_engine(settings.database_url)
    Base.metadata.drop_all(engine)
    init_db(engine)
    factory = make_session_factory(engine)
    with factory.begin() as s:
        s.add(Tenant(id="firm-a", name="Firm A"))
        s.flush()
        s.add(Client(id="a-client", tenant_id="firm-a", name="A Client", jurisdiction="in"))
    reader = create_engine(settings.database_url)
    yield Db(request.param, settings, engine, factory, reader)
    reader.dispose()
    if request.param == "postgres":
        with engine.begin() as conn:
            conn.execute(text("DROP FUNCTION IF EXISTS lodgr_test_refuse_commit() CASCADE"))
    Base.metadata.drop_all(engine)
    engine.dispose()


@dataclass
class Firm:
    db: Db
    app: FastAPI
    partner: str
    token: str  # the partner's token every request is sent with
    other_token_id: str  # another token of the partner's, the one a revocation revokes

    def send(self, write: str, client: TestClient) -> Any:
        headers = {"Authorization": f"Bearer {self.token}"}
        if write == "queue_a_task":
            return client.post("/api/tasks", headers=headers, json=TASK)
        return client.delete(f"/api/tokens/{self.other_token_id}", headers=headers)

    def stored(self, write: str) -> set[str]:
        """What of ``write`` is committed, read from the test's own connection: the ids of the
        tasks queued, or of the tokens revoked (with their ``token.revoked`` audit events)."""
        with Session(self.db.reader) as s:
            if write == "queue_a_task":
                return set(s.scalars(select(Task.id)))
            revoked = set(s.scalars(select(ApiToken.id).where(ApiToken.revoked_at.is_not(None))))
            audited = set(s.scalars(select(AuditEvent.subject).where(AuditEvent.action == "token.revoked")))
            assert revoked == audited
            return revoked

    def counts(self) -> tuple[dict[str, int], int]:
        a = self.app.state.admission
        with a.lock:
            return dict(a.in_flight), a.admitted


@pytest.fixture
def firm(db: Db) -> Firm:
    with db.factory.begin() as s:
        partner = identity.create_user(
            s,
            tenant_id="firm-a",
            name="Partner (synthetic)",
            role=Role.PARTNER,
            membership_body=MembershipBody.ICAI,
            membership_number="990001",
            client_id=None,
            actor="test",
        )
        token = identity.issue_token(s, partner, label="used", actor="test").token
        other = identity.issue_token(s, partner, label="revoked", actor="test").token_id
        partner_id = partner.id
    return Firm(db, create_app(db.settings), partner_id, token, other)


def _reading_at_answer(app: ASGIApp, read: Callable[[], set[str]]) -> tuple[ASGIApp, list[set[str]]]:
    """``app``, with ``read()`` run as each response starts (before its first byte is sent)."""
    seen: list[set[str]] = []

    async def reading(scope: Scope, receive: Receive, send: Send) -> None:
        async def send_after_reading(message: Message) -> None:
            if message["type"] == "http.response.start":
                seen.append(read())
            await send(message)

        await app(scope, receive, send_after_reading)

    return reading, seen


@pytest.mark.parametrize("write", WRITES)
def test_a_write_is_committed_before_it_is_answered(firm: Firm, write: str) -> None:
    """The write is visible to any other connection from the moment its answer starts: a client
    holding the 202 / 204 can read it at once, from any request."""
    assert firm.stored(write) == set()
    wrapped, seen = _reading_at_answer(firm.app, lambda: firm.stored(write))
    answer = firm.send(write, TestClient(wrapped))
    assert answer.status_code == (202 if write == "queue_a_task" else 204), answer.text
    written = answer.json()["id"] if write == "queue_a_task" else firm.other_token_id
    assert seen == [{written}], "the answer started before the write was committed"
    assert firm.counts() == ({}, 0)


def _refuse_commits(firm: Firm, write: str) -> Callable[[], None]:
    """From now on the app's commits of ``write`` fail; the returned function ends that."""
    if firm.db.name == "postgres":
        table = "tasks" if write == "queue_a_task" else "api_tokens"
        with firm.db.engine.begin() as conn:
            conn.execute(text(_REFUSE_FUNCTION))
            conn.execute(text(_REFUSE_TRIGGER.format(table=table)))

        def allow() -> None:
            with firm.db.engine.begin() as conn:
                conn.execute(text(f"DROP TRIGGER lodgr_test_refuse_commit ON {table}"))

        return allow

    engine: Engine = firm.app.state.factory.kw["bind"]  # the app's engine, not the test's

    def refuse(_conn: Any) -> None:
        raise RuntimeError("commit refused by the test")

    event.listen(engine, "commit", refuse)
    return lambda: event.remove(engine, "commit", refuse)


@pytest.mark.parametrize("write", WRITES)
def test_a_commit_that_fails_is_not_answered_as_a_success(firm: Firm, write: str) -> None:
    """The commit fails: the answer is 500, not the 202 / 204 the endpoint had prepared, and nothing
    of the write is stored (no task; the token still valid, no audit event). The request's turn and
    connection are given back: once commits succeed again, the same request succeeds."""
    client = TestClient(firm.app, raise_server_exceptions=False)
    assert client.get("/api/me", headers={"Authorization": f"Bearer {firm.token}"}).status_code == 200
    allow = _refuse_commits(firm, write)
    answer = firm.send(write, client)
    assert answer.status_code == 500, f"answered {answer.status_code} for a write that was not stored"
    assert firm.stored(write) == set()
    assert firm.counts() == ({}, 0)

    allow()
    again = firm.send(write, client)
    assert again.status_code == (202 if write == "queue_a_task" else 204), again.text
    assert len(firm.stored(write)) == 1
    assert firm.counts() == ({}, 0)
