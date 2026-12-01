"""Tenancy isolation for M2 documents: firm B cannot upload to, list, read, download or reconcile
firm A's client documents, and one client's documents never feed another client's reconciliation.

Source: CLAUDE.md "Data protection" (per-client tenancy) and agents/team1.md safety suites
(tenancy isolation: one firm's or client's data is never readable through another's identity).
Golden: in-reco-2026q2 (documents). Interfaces: tests/m2_support.py items 1-2 and 5; M0 identifies
the firm by the X-Lodgr-Tenant header (app/api.py).
"""

from __future__ import annotations

import pytest

from tests.acceptance_support import Harness
from tests.m2_support import document_bytes, upload, upload_ok

A, B = "firm-a", "firm-b"
DATASET = "in-reco-2026q2"
STATEMENT = "bank_2026-07.csv"


@pytest.fixture
def two_firms(harness: Harness) -> Harness:
    harness.seed_tenant(A, "Firm A")
    harness.seed_tenant(B, "Firm B")
    harness.seed_client(A, "a-client", "A's client", "in", None)
    harness.seed_client(A, "a-other-client", "A's other client", "in", None)
    harness.seed_client(B, "b-client", "B's client", "in", None)
    for firm, client in ((A, "a-client"), (A, "a-other-client"), (B, "b-client")):
        r = harness.put_profile(firm, client, {"tally_bank_ledger": "ZZZ Bank Current Account"})
        assert r.status_code == 200, r.text[:300]
    return harness


def _a_document(h: Harness) -> str:
    """Firm A uploads a bank statement and its Tally export for a-client; return the statement's id."""
    body = upload_ok(h, A, "a-client", STATEMENT, document_bytes(DATASET, STATEMENT))
    upload_ok(
        h, A, "a-client", "tally_daybook_2026q2.xml", document_bytes(DATASET, "tally_daybook_2026q2.xml")
    )
    h.drain()
    return str(body["document_id"])


def test_firm_cannot_upload_to_another_firms_client(two_firms: Harness) -> None:
    """Source: CLAUDE.md per-client tenancy. Firm B's upload naming firm A's client is 404, and
    nothing is stored or queued: A's listing stays empty and the worker has nothing to run."""
    r = upload(two_firms, B, "a-client", STATEMENT, document_bytes(DATASET, STATEMENT))
    assert r.status_code == 404
    assert two_firms.drain() == []
    listed = two_firms.api.get("/api/clients/a-client/documents", headers=two_firms.headers(A))
    assert listed.status_code == 200, (
        f"firm A must be able to list its own client's documents: {listed.text[:200]}"
    )
    assert listed.json() == []


def test_firm_cannot_list_read_or_download_another_firms_documents(two_firms: Harness) -> None:
    """Source: CLAUDE.md per-client tenancy. Firm A's document is visible to A and 404 to B through
    every read path, including B's own client path with A's document id."""
    doc_id = _a_document(two_firms)
    own = two_firms.api.get(f"/api/clients/a-client/documents/{doc_id}/content", headers=two_firms.headers(A))
    assert own.status_code == 200 and own.content == document_bytes(DATASET, STATEMENT)
    for path in (
        "/api/clients/a-client/documents",
        f"/api/clients/a-client/documents/{doc_id}",
        f"/api/clients/a-client/documents/{doc_id}/content",
        f"/api/clients/b-client/documents/{doc_id}",
        f"/api/clients/b-client/documents/{doc_id}/content",
    ):
        r = two_firms.api.get(path, headers=two_firms.headers(B))
        assert r.status_code == 404, (path, r.status_code)


def test_firm_cannot_reconcile_another_firms_client(two_firms: Harness) -> None:
    """Source: CLAUDE.md per-client tenancy. ``reconcile.requested`` from firm B naming A's client
    is refused (404) and nothing runs."""
    _a_document(two_firms)
    payload = {
        "client_id": "a-client",
        "kind": "bank",
        "period_start": "2026-07-01",
        "period_end": "2026-09-30",
    }
    assert two_firms.submit(B, "reconcile.requested", payload).status_code == 404
    assert two_firms.drain() == []


@pytest.mark.parametrize(("firm", "client"), [(B, "b-client"), (A, "a-other-client")])
def test_another_clients_documents_never_feed_a_reconciliation(
    two_firms: Harness, firm: str, client: str
) -> None:
    """Source: CLAUDE.md per-client tenancy and non-negotiable 5. With documents uploaded only for
    a-client, reconciling firm B's client or A's other client finds no bank statement: outcome
    unknown, ``document.bank_statement`` missing, and A's document id appears nowhere in it."""
    doc_id = _a_document(two_firms)
    task = two_firms.run_task(
        firm,
        "reconcile.requested",
        {"client_id": client, "kind": "bank", "period_start": "2026-07-01", "period_end": "2026-09-30"},
    )
    assert task["outcome"] == "unknown", task["summary"]
    assert "document.bank_statement" in (task["result"] or {}).get("missing", [])
    assert doc_id not in str(task)
