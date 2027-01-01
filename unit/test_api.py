from __future__ import annotations

from pathlib import Path

import pytest
from conftest import make_settings
from fastapi import HTTPException
from fastapi.testclient import TestClient
from payloads import VALID_PAYLOADS
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app import identity
from app.agents import AGENTS
from app.agents.base import NotImplementedAgent
from app.api import _resolve_audit_caller
from app.identity import MembershipBody, Role
from app.models import AuditEvent, User
from app.task_types import TASK_TYPES

A = {"X-Lodgr-Tenant": "firm-a"}
B = {"X-Lodgr-Tenant": "firm-b"}


def test_every_task_type_has_a_sample_payload() -> None:
    assert set(VALID_PAYLOADS) == set(TASK_TYPES)


@pytest.mark.parametrize("task_type", sorted(TASK_TYPES))
def test_every_task_type_is_accepted(api: TestClient, task_type: str) -> None:
    r = api.post("/api/tasks", headers=A, json={"task_type": task_type, "payload": VALID_PAYLOADS[task_type]})
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["status"] == "queued"
    assert body["agent"] == TASK_TYPES[task_type].agent


def test_unknown_task_type_is_rejected(api: TestClient) -> None:
    r = api.post("/api/tasks", headers=A, json={"task_type": "return.file", "payload": {}})
    assert r.status_code == 422


def test_invalid_payload_is_rejected(api: TestClient) -> None:
    payload = {**VALID_PAYLOADS["reconcile.requested"], "period_end": "2026-01-01"}
    r = api.post("/api/tasks", headers=A, json={"task_type": "reconcile.requested", "payload": payload})
    assert r.status_code == 422
    extra = {**VALID_PAYLOADS["digest.requested"], "surprise": 1}
    r = api.post("/api/tasks", headers=A, json={"task_type": "digest.requested", "payload": extra})
    assert r.status_code == 422


def test_health_check_caps_identifiers_at_1000(api: TestClient) -> None:
    payload = {"jurisdiction": "au", "identifiers": ["53900000001"] * 1001}
    r = api.post("/api/tasks", headers=A, json={"task_type": "health_check.requested", "payload": payload})
    assert r.status_code == 422


def test_unknown_tenant_and_missing_header(api: TestClient) -> None:
    body = {"task_type": "digest.requested", "payload": VALID_PAYLOADS["digest.requested"]}
    assert api.post("/api/tasks", headers={"X-Lodgr-Tenant": "nobody"}, json=body).status_code == 404
    assert api.post("/api/tasks", json=body).status_code == 422


def test_tenancy_isolation(api: TestClient) -> None:
    body = {"task_type": "digest.requested", "payload": VALID_PAYLOADS["digest.requested"]}
    task_id = api.post("/api/tasks", headers=A, json=body).json()["id"]
    assert api.get(f"/api/tasks/{task_id}", headers=A).status_code == 200
    assert api.get(f"/api/tasks/{task_id}", headers=B).status_code == 404


def test_cannot_queue_work_for_another_firms_client(api: TestClient) -> None:
    payload = {**VALID_PAYLOADS["notice.received"], "client_id": "b-client"}
    r = api.post("/api/tasks", headers=A, json={"task_type": "notice.received", "payload": payload})
    assert r.status_code == 404


def test_agents_listing(api: TestClient) -> None:
    agents = api.get("/api/agents").json()
    assert len(agents) == 8
    assert {a["name"] for a in agents} == set(AGENTS)
    assert all(a["access"] and a["pricing"] for a in agents)


def test_the_list_of_agents_says_what_each_one_does_today(api: TestClient) -> None:
    """ISS-0176: ``job`` is what an agent is for, built or not, and the list gave only that. unit/test_site_data.py
    compares the words of ``today`` with the code."""
    for listed in api.get("/api/agents").json():
        agent = AGENTS[listed["name"]]
        assert (listed["job"], listed["today"]) == (agent.info.job, agent.info.today)
        assert (listed["today"] is None) == isinstance(agent, NotImplementedAgent), listed["name"]


def test_task_types_listing_has_schemas(api: TestClient) -> None:
    types = api.get("/api/task-types").json()
    assert set(types) == set(TASK_TYPES)
    assert all("properties" in t["payload_schema"] for t in types.values())


def test_health_and_trust(api: TestClient) -> None:
    assert api.get("/healthz").json()["mode"] == "test"
    trust = api.get("/api/trust").json()
    assert trust["outbound_hosts"] == ["127.0.0.1:8100"]
    assert not any(c["verified_live"] for c in trust["connectors"])
    assert "not tax or legal advice" in trust["disclaimer"]


def test_audit_chain_verifies_after_api_use(api: TestClient) -> None:
    body = {"task_type": "digest.requested", "payload": VALID_PAYLOADS["digest.requested"]}
    api.post("/api/tasks", headers=A, json=body)
    # Authenticated since ISS-0034 (the header path, as this test mode allows); was unauthenticated.
    report = api.get("/api/audit/verify", headers=A).json()
    assert report["ok"] is True
    assert report["events"] >= 1


# -- GET /api/audit/verify (ISS-0034) -------------------------------------------------------------

DIGEST = {"task_type": "digest.requested", "payload": VALID_PAYLOADS["digest.requested"]}
_NUMBERS = iter(range(990_101, 990_199))  # synthetic membership numbers


def _token(factory: sessionmaker[Session], tenant_id: str, role: Role) -> dict[str, str]:
    signs = role in identity.SIGNING_ROLES
    with factory.begin() as s:
        user = identity.create_user(
            s,
            tenant_id=tenant_id,
            name=f"{role} (synthetic)",
            role=role,
            membership_body=MembershipBody.ICAI if signs else None,
            membership_number=str(next(_NUMBERS)) if signs else None,
            client_id=f"{tenant_id[-1]}-client" if role is Role.CLIENT else None,
            actor="test",
        )
        issued = identity.issue_token(s, s.get_one(User, user.id), label=None, actor="test")
    return {"Authorization": f"Bearer {issued.token}"}


def _count(factory: sessionmaker[Session], tenant_id: str | None = None) -> int:
    query = select(func.count()).select_from(AuditEvent)
    if tenant_id is not None:
        query = query.where(AuditEvent.tenant_id == tenant_id)
    with factory() as s:
        return s.scalar(query) or 0


def _hashes(factory: sessionmaker[Session]) -> list[str]:
    with factory() as s:
        return list(s.scalars(select(AuditEvent.hash)))


def test_audit_verify_needs_a_token_and_reveals_no_other_firm(
    api: TestClient, factory: sessionmaker[Session]
) -> None:
    for headers in ({}, {"Authorization": "Bearer lodgr_not_a_token"}, {"Authorization": "Basic x"}):
        r = api.get("/api/audit/verify", headers=headers)
        assert r.status_code == 401, (headers, r.text)
        assert r.headers["WWW-Authenticate"] == "Bearer"
        assert "events" not in r.text and "hash" not in r.text

    partner_a = _token(factory, "firm-a", Role.PARTNER)
    partner_b = _token(factory, "firm-b", Role.PARTNER)
    assert api.post("/api/tasks", headers=partner_a, json=DIGEST).status_code == 202
    first = api.get("/api/audit/verify", headers=partner_a)
    assert first.status_code == 200, first.text
    assert first.json() == {"ok": True, "events": _count(factory, "firm-a")}
    assert _count(factory, "firm-a") < _count(factory)  # firm-b's events are in the chain too

    # Another firm's activity changes nothing in firm-a's answer, and firm-b sees only its own.
    for _ in range(3):
        assert api.post("/api/tasks", headers=partner_b, json=DIGEST).status_code == 202
    assert api.get("/api/audit/verify", headers=partner_a).json() == first.json()
    assert api.get("/api/audit/verify", headers=partner_b).json() == {
        "ok": True,
        "events": _count(factory, "firm-b"),
    }
    # No event hash (chain head or otherwise) is ever in an answer.
    answers = (
        api.get("/api/audit/verify", headers=partner_a).text + api.get("/api/audit/verify", headers=A).text
    )
    assert not any(h in answers for h in _hashes(factory))


def test_audit_verify_roles(api: TestClient, factory: sessionmaker[Session]) -> None:
    for role in (Role.PARTNER, Role.MANAGER):
        r = api.get("/api/audit/verify", headers=_token(factory, "firm-a", role))
        assert r.status_code == 200, (role, r.text)
    for role in (Role.PREPARER, Role.ARTICLE, Role.VIEWER, Role.CLIENT):
        r = api.get("/api/audit/verify", headers=_token(factory, "firm-a", role))
        assert r.status_code == 403, (role, r.text)
        assert "events" not in r.text


def test_audit_verify_header_path_is_scoped_and_never_in_production(
    tmp_path: Path, api: TestClient, factory: sessionmaker[Session]
) -> None:
    api.post("/api/tasks", headers=B, json=DIGEST)
    assert api.get("/api/audit/verify", headers=A).json() == {"ok": True, "events": _count(factory, "firm-a")}
    assert api.get("/api/audit/verify", headers={"X-Lodgr-Tenant": "nobody"}).status_code == 404
    for mode in ("demo", "test", "production"):
        settings = make_settings(tmp_path, LODGR_MODE=mode)
        with factory() as s:
            with pytest.raises(HTTPException) as exc:
                _resolve_audit_caller(s, settings, None, None)
            assert exc.value.status_code == 401
            if mode == "production":
                with pytest.raises(HTTPException) as exc:
                    _resolve_audit_caller(s, settings, None, "firm-a")
                assert exc.value.status_code == 401
            else:
                assert _resolve_audit_caller(s, settings, None, "firm-a").tenant_id == "firm-a"


def test_audit_verify_failure_reveals_no_position_or_cause(
    api: TestClient, factory: sessionmaker[Session]
) -> None:
    partner_a = _token(factory, "firm-a", Role.PARTNER)
    for headers in (B, B, A, B):
        assert api.post("/api/tasks", headers=headers, json=DIGEST).status_code == 202
    with factory() as s:
        b_seq = s.scalar(select(func.max(AuditEvent.seq)).where(AuditEvent.tenant_id == "firm-b"))
    with factory.begin() as s:  # an attacker with raw DB access drops the guard first
        s.execute(text("DROP TRIGGER audit_events_no_update"))
        s.execute(text("UPDATE audit_events SET actor = 'forged' WHERE seq = :seq"), {"seq": b_seq})
    r = api.get("/api/audit/verify", headers=partner_a)
    assert r.status_code == 200
    assert r.json() == {"ok": False, "events": _count(factory, "firm-a")}
