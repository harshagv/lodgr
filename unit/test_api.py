from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from payloads import VALID_PAYLOADS

from app.agents import AGENTS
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
    report = api.get("/api/audit/verify").json()
    assert report["ok"] is True
    assert report["events"] >= 1
