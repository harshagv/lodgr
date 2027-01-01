"""Refused approvals and exports (ISS-0042) on real PostgreSQL: several at the same moment, beside a step that is
allowed, and one whose event the database refuses.

Runs only with `-m postgres` and LODGR_TEST_DATABASE_URL set (CI's postgres-queue job).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from test_returns_postgres import (  # noqa: F401 - ``pg`` and ``team`` are fixtures
    PG,
    TIMEOUT,
    Racer,
    _waits_for_a_lock,
    pg,
    team,
)
from test_returns_workflow import OTHER, _auth

from app import audit, identity
from app.api import create_app
from app.identity import Role
from app.models import AuditEvent

pytestmark = pytest.mark.postgres

APPROVAL, EXPORT = "return.approval_refused", "return.export_refused"


@pytest.fixture
def app(pg: PG) -> FastAPI:  # noqa: F811
    return create_app(pg.settings)


def _approve(
    app: FastAPI, auth: dict[str, str], return_id: str, version: str
) -> Callable[[], httpx.Response]:
    body = {"version": version, "acknowledged_flags": [OTHER]}
    return lambda: TestClient(app).post(f"/api/returns/{return_id}/approve", headers=auth, json=body)


def _export(app: FastAPI, auth: dict[str, str], return_id: str, version: str) -> Callable[[], httpx.Response]:
    body = {"version": version, "dry_run_id": "0" * 32, "format": "json"}
    return lambda: TestClient(app).post(f"/api/returns/{return_id}/exports", headers=auth, json=body)


def _refusals(db: PG) -> list[tuple[str, str]]:
    with db.factory() as s:
        rows = s.execute(
            select(AuditEvent.actor, AuditEvent.action)
            .where(AuditEvent.action.in_((APPROVAL, EXPORT)))
            .order_by(AuditEvent.seq)
        )
        return [(actor, action) for actor, action in rows]


def test_refusals_that_wait_for_the_chain_hold_nothing_else_and_are_all_recorded(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    app: FastAPI,
) -> None:
    """Somebody else has the audit chain, and two people are refused at the same moment. Both wait for it, with the
    return and their own rows free for everybody (their transactions are over). Then both are in the log, one
    linked to the other."""
    return_id, version = team["return"], pg.in_review(team["return"], team["preparer"])
    refused = {
        "R1": _approve(app, _auth(pg.factory, team["preparer"]), return_id, version),
        "R2": _export(app, _auth(pg.factory, team["manager"]), return_id, version),
    }
    with pg.engine.connect() as holder:
        holder.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": audit._PG_LOCK_KEY})
        racers = [Racer(name, send) for name, send in refused.items()]
        assert _waits_for_a_lock(pg.engine, racers[0], count=2)
        with pg.engine.connect() as anybody:
            anybody.execute(text("SELECT 1 FROM returns WHERE id = :i FOR UPDATE NOWAIT"), {"i": return_id})
            anybody.execute(text("SELECT 1 FROM users FOR UPDATE NOWAIT"))
            anybody.execute(text("SELECT 1 FROM api_tokens FOR UPDATE NOWAIT"))
            anybody.rollback()
        assert _refusals(pg) == []
        holder.rollback()
    assert [r.done().value.status_code for r in racers] == [403, 409]
    assert sorted(_refusals(pg)) == sorted([(team["preparer"], APPROVAL), (team["manager"], EXPORT)])
    pg.chain_ok()


def test_a_flood_of_refusals_beside_an_approval_leaves_one_sound_chain(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    app: FastAPI,
) -> None:
    """Six people send refused requests, one after the other each, while the manager approves. Every refusal is one
    event, the approval goes through, and nothing deadlocks."""
    return_id, version = team["return"], pg.in_review(team["return"], team["preparer"])
    people = [pg.user(Role.VIEWER) for _ in range(6)]

    def flood(auth: dict[str, str]) -> Callable[[], list[int]]:
        steps = (_approve(app, auth, return_id, version), _export(app, auth, return_id, version))
        return lambda: [step().status_code for _ in range(10) for step in steps]

    racers = [Racer(f"F{i}", flood(_auth(pg.factory, who))) for i, who in enumerate(people)]
    approval = _approve(app, _auth(pg.factory, team["manager2"]), return_id, version)()
    assert [r.done().value for r in racers] == [[403] * 20] * len(people)
    assert approval.status_code == 201, approval.text
    each = [(who, action) for who in people for action in (APPROVAL, EXPORT) for _ in range(10)]
    assert sorted(_refusals(pg)) == sorted(each)
    pg.chain_ok()


def test_a_stranger_does_not_wait_for_the_firm_whose_return_it_is(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    app: FastAPI,
) -> None:
    """Our return is locked, as while somebody works on it. A partner of another firm who asks for it is answered
    at once, as for an id that nobody has: neither the answer nor how long it takes says that it is there."""
    return_id = team["return"]
    stranger = pg.user(Role.PARTNER, "990001", tenant="firm-c")
    auth = _auth(pg.factory, stranger)
    version = pg.ret(return_id).version
    with pg.engine.connect() as ours:
        ours.execute(text("SELECT 1 FROM returns WHERE id = :i FOR UPDATE"), {"i": return_id})
        asking = Racer("S", lambda: [_approve(app, auth, i, version)() for i in (return_id, "0" * 32)])
        asking.thread.join(TIMEOUT)
        assert not asking.thread.is_alive(), "the stranger waits for our return"
        ours.rollback()
    there, nowhere = asking.done().value
    assert (there.status_code, there.json()) == (nowhere.status_code, nowhere.json()) == (404, there.json())
    with pg.factory() as s:
        events = list(s.scalars(select(AuditEvent).where(AuditEvent.action == APPROVAL)))
    assert [(e.tenant_id, e.actor, e.subject) for e in events] == [
        ("firm-c", stranger, return_id),
        ("firm-c", stranger, "0" * 32),
    ]
    assert events[0].data == events[1].data


def test_a_role_that_may_not_sign_or_export_does_not_wait_for_a_return_that_is_there(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    app: FastAPI,
) -> None:
    """Our return is locked, as while somebody works on it. People of the firm whose role may not approve or export it
    are answered at once, as for an id that nothing has: how long it takes does not say either that it is there
    (ISS-0131)."""
    return_id, version = team["return"], pg.ret(team["return"]).version
    with pg.factory.begin() as s:
        client = identity.create_user(
            s,
            tenant_id="firm-a",
            name="client (synthetic)",
            role=Role.CLIENT,
            membership_body=None,
            membership_number=None,
            client_id="a-client",
            actor="test",
        ).id
    viewer = pg.user(Role.VIEWER)
    steps = [
        step(app, _auth(pg.factory, who), i, version)
        for who, step in (
            (client, _approve),
            (client, _export),
            (viewer, _approve),
            (viewer, _export),
            (team["preparer"], _approve),
        )
        for i in (return_id, "0" * 32)
    ]
    with pg.engine.connect() as somebody:
        somebody.execute(text("SELECT 1 FROM returns WHERE id = :i FOR UPDATE"), {"i": return_id})
        asking = Racer("R", lambda: [step() for step in steps])
        asking.thread.join(TIMEOUT)
        assert not asking.thread.is_alive(), "somebody waits for a return that is not for them"
        somebody.rollback()
    answers = [(r.status_code, r.json()) for r in asking.done().value]
    assert {status for status, _ in answers} == {403} and answers[0::2] == answers[1::2]


def test_the_servers_log_does_not_show_the_row_that_postgresql_refused(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    app: FastAPI,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """PostgreSQL's error says what is wrong and then shows the whole row, with the user's id."""
    with pg.engine.begin() as conn:
        conn.execute(
            text(
                "ALTER TABLE audit_events ADD CONSTRAINT test_refuses"
                f" CHECK (action <> '{APPROVAL}') NOT VALID"
            )
        )
    auth = _auth(pg.factory, team["preparer"])
    caplog.clear()
    answer = _approve(app, auth, team["return"], pg.ret(team["return"]).version)()
    assert answer.status_code == 403 and _refusals(pg) == []
    lines: list[Any] = [r for r in caplog.records if r.levelno >= logging.ERROR]
    (said,) = [logging.Formatter().format(r) for r in lines]
    assert "CheckViolation" in said and '"test_refuses"' in said and team["return"] in said
    assert team["preparer"] not in said and "Failing row" not in said
    pg.chain_ok()
