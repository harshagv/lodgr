"""Membership uniqueness on real PostgreSQL (ISS-0035): a request racing another transaction for the
same membership gets 409, never 500.

Runs only with `-m postgres` and LODGR_TEST_DATABASE_URL set (CI's postgres-queue job).
"""

from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import make_settings
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text

from app import identity
from app.api import create_app
from app.db import Base, make_engine, make_session_factory
from app.identity import MembershipBody, Role
from app.models import AuditEvent, MembershipHolder, Tenant, User

pytestmark = pytest.mark.postgres


def _wait_until_a_backend_waits_for_a_lock(engine: Engine, timeout: float = 20.0) -> None:
    """Until another connection is blocked on a row or transaction lock: the request has passed its
    check_membership read (it found no holder) and its write now waits for the open transaction."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with engine.begin() as conn:  # a new transaction each time: pg_stat_activity is a snapshot
            waiting = conn.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
                    " AND pid <> pg_backend_pid() AND wait_event_type = 'Lock'"
                )
            ).scalar_one()
        if waiting:
            return
        time.sleep(0.02)
    raise AssertionError("the request never waited for the other transaction's membership")


@pytest.mark.parametrize("number", ["990001", "99-0001"])
@pytest.mark.parametrize("via", ["post", "patch"])
def test_concurrent_duplicate_memberships_get_409_not_500(
    pg_url: str, tmp_path: Path, via: str, number: str
) -> None:
    engine = make_engine(pg_url)
    Base.metadata.drop_all(engine)
    app = create_app(make_settings(tmp_path, DATABASE_URL=pg_url))  # init_db creates the tables
    factory = make_session_factory(engine)
    tenant = f"t-{uuid.uuid4().hex[:8]}"
    with factory.begin() as s:
        s.add(Tenant(id=tenant, name="PG"))
        s.flush()
        partner = identity.create_user(
            s,
            tenant_id=tenant,
            name="Partner (synthetic)",
            role=Role.PARTNER,
            membership_body=MembershipBody.ICAI,
            membership_number="880001",
            client_id=None,
            actor="test",
        )
        token = identity.issue_token(s, partner, label=None, actor="test").token
        prep = identity.create_user(
            s,
            tenant_id=tenant,
            name="Preparer (synthetic)",
            role=Role.PREPARER,
            membership_body=None,
            membership_number=None,
            client_id=None,
            actor="test",
        )
        prep_id = prep.id
    membership: dict[str, Any] = {"membership_body": "ICAI", "membership_number": number}
    if via == "post":
        method, url, body = (
            "POST",
            "/api/users",
            {"name": "Twin (synthetic)", "role": "manager", **membership},
        )
    else:
        method, url, body = "PATCH", f"/api/users/{prep_id}", {"role": "manager", **membership}

    answers: list[httpx.Response] = []
    with TestClient(app, raise_server_exceptions=False) as client:
        # The other transaction takes ICAI 990001 and stays open while the request runs.
        first = factory()
        first.begin()
        try:
            identity.create_user(
                first,
                tenant_id=tenant,
                name="First (synthetic)",
                role=Role.MANAGER,
                membership_body=MembershipBody.ICAI,
                membership_number="990001",
                client_id=None,
                actor="test",
            )
            request = threading.Thread(
                target=lambda: answers.append(
                    client.request(method, url, headers={"Authorization": f"Bearer {token}"}, json=body)
                )
            )
            request.start()
            _wait_until_a_backend_waits_for_a_lock(engine)
            first.commit()
        finally:
            first.close()
        request.join(timeout=30)
    assert len(answers) == 1, "the request did not finish"
    assert answers[0].status_code == 409, answers[0].text

    with factory() as s:
        managers = s.scalars(select(User).where(User.tenant_id == tenant, User.role == "manager")).all()
        assert [m.name for m in managers] == ["First (synthetic)"]
        assert s.get_one(User, prep_id).role == "preparer"
        holders = s.scalars(select(MembershipHolder).where(MembershipHolder.tenant_id == tenant)).all()
        assert sorted((h.membership_body, h.membership_key) for h in holders) == [
            ("ICAI", "880001"),
            ("ICAI", "990001"),
        ]
        actions = s.scalars(select(AuditEvent.action).where(AuditEvent.tenant_id == tenant)).all()
        assert actions.count("user.created") == 3 and "user.role_changed" not in actions
    engine.dispose()
