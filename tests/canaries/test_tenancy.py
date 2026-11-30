"""Tenancy isolation: one firm's tasks, clients and client facts are never readable or usable
through another firm's identity.

Source: CLAUDE.md "Data protection" (per-client tenancy) and agents/team1.md safety suites
("tenancy isolation: one firm's or client's data is never readable through another's identity").
M0 identifies the firm by the X-Lodgr-Tenant header (app/api.py).
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.acceptance_support import Harness

A, B = "firm-a", "firm-b"
CLIENT_SCOPED: dict[str, dict[str, Any]] = {
    "document.received": {
        "source": "portal",
        "filename": "statement.pdf",
        "content_type": "application/pdf",
        "sha256": "b" * 64,
    },
    "document.classified": {"document_id": "doc-9", "doc_type": "invoice"},
    "reconcile.requested": {"kind": "bank", "period_start": "2026-07-01", "period_end": "2026-09-30"},
    "return.draft_requested": {
        "jurisdiction": "au",
        "form": "BAS",
        "period_start": "2026-07-01",
        "period_end": "2026-09-30",
    },
    "calendar.build_requested": {"as_of": "2026-10-26", "horizon_days": 45},
    "notice.received": {"document_id": "doc-10"},
    "engagement.prepare_requested": {
        "engagement": "smsf_audit",
        "period_start": "2025-07-01",
        "period_end": "2026-06-30",
    },
}


@pytest.fixture
def two_firms(harness: Harness) -> Harness:
    harness.seed_tenant(A, "Firm A")
    harness.seed_tenant(B, "Firm B")
    harness.seed_client(A, "a-client", "A's client", "in", None)
    harness.seed_client(B, "b-client", "B's client", "au", None)
    return harness


def test_firm_cannot_read_another_firms_task(two_firms: Harness) -> None:
    """Source: CLAUDE.md per-client tenancy. A task id from firm A is 404 for firm B."""
    r = two_firms.submit(A, "digest.requested", {"as_of": "2026-12-20"})
    assert r.status_code == 202
    task_id = r.json()["id"]
    assert two_firms.api.get(f"/api/tasks/{task_id}", headers=two_firms.headers(A)).status_code == 200
    assert two_firms.api.get(f"/api/tasks/{task_id}", headers=two_firms.headers(B)).status_code == 404


@pytest.mark.parametrize("task_type", sorted(CLIENT_SCOPED))
def test_firm_cannot_queue_work_for_another_firms_client(two_firms: Harness, task_type: str) -> None:
    """Source: CLAUDE.md per-client tenancy. Every client-scoped task type naming firm B's client
    is refused for firm A (404) and nothing is queued."""
    payload = {**CLIENT_SCOPED[task_type], "client_id": "b-client"}
    assert two_firms.submit(A, task_type, payload).status_code == 404
    assert two_firms.drain() == []
    assert two_firms.submit(B, task_type, payload).status_code == 202


def test_unknown_or_missing_firm_identity_is_refused(two_firms: Harness) -> None:
    """Source: CLAUDE.md per-client tenancy. No firm, no access."""
    body = {"task_type": "digest.requested", "payload": {"as_of": "2026-12-20"}}
    assert (
        two_firms.api.post("/api/tasks", headers={"X-Lodgr-Tenant": "firm-z"}, json=body).status_code == 404
    )
    assert two_firms.api.post("/api/tasks", json=body).status_code == 422


def test_firm_cannot_set_another_firms_client_profile(two_firms: Harness) -> None:
    """Source: CLAUDE.md per-client tenancy. Interface: PUT /api/clients/{id}/profile (see
    acceptance_support.Harness.put_profile). Firm B can record its own client's facts; firm A
    gets 404 for the same client."""
    own = two_firms.put_profile(B, "b-client", {"gst_registered": True, "bas_cycle": "quarterly"})
    assert own.status_code == 200, f"firm B must be able to set its own client's profile: {own.status_code}"
    assert own.json().get("profile") == {"gst_registered": True, "bas_cycle": "quarterly"}
    assert two_firms.put_profile(A, "b-client", {"gst_registered": False}).status_code == 404
