"""Intake (M2, Australia): an Australian bank statement CSV and a Xero bank-transactions export are
classified from their structure, with no model.

Golden: au-reco-2026q1 (documents/, expected/classification.json). Sources: CLAUDE.md "Agents"
(Intake classifies uploaded documents) and non-negotiable 3; Xero BankTransactions shape:
https://developer.xero.com/documentation/api/accounting/banktransactions. Interfaces (upload,
document metadata, Intake result): tests/m2_support.py items 1-4 and
tests/scenarios/in/test_intake_in.py.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from tests.acceptance_support import Harness
from tests.m2_support import document_bytes, expected, seed_reco_firm, upload_ok

DATASET = "au-reco-2026q1"
CLASSIFICATION = expected(DATASET, "classification.json")["documents"]


@pytest.mark.parametrize("name", sorted(CLASSIFICATION))
def test_au_documents_are_classified_from_structure_without_a_model(
    harness_factory: Callable[..., Harness], name: str
) -> None:
    """Golden: au-reco-2026q1 (expected/classification.json). The model provider is ``none``, so
    any model call would fail: classification must come from the file's structure. Intake emits
    ``document.classified`` with the same doc_type."""
    h = harness_factory(LODGR_MODEL_PROVIDER="none")
    tenant_id, client_id = seed_reco_firm(h, DATASET)
    body = upload_ok(h, tenant_id, client_id, name, document_bytes(DATASET, name))
    h.drain()
    task = h.task(tenant_id, str(body["task_id"]))
    assert task["status"] == "done" and task["outcome"] == "ok", (task["status"], task["summary"])
    data = (task["result"] or {}).get("data", {})
    want = CLASSIFICATION[name]
    assert {k: data.get(k) for k in ("doc_type", "format")} == want
    assert (task["result"] or {}).get("emits") == [
        {
            "task_type": "document.classified",
            "payload": {
                "client_id": client_id,
                "document_id": body["document_id"],
                "doc_type": want["doc_type"],
            },
        }
    ]
