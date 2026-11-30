"""One valid payload per task type, shared by unit tests."""

VALID_PAYLOADS: dict[str, dict[str, object]] = {
    "health_check.requested": {"jurisdiction": "in", "identifiers": ["29ZZZCK0001A1ZQ"]},
    "document.received": {
        "client_id": "a-client",
        "source": "portal",
        "filename": "stmt.pdf",
        "content_type": "application/pdf",
        "sha256": "a" * 64,
    },
    "document.classified": {"client_id": "a-client", "document_id": "doc-1", "doc_type": "bank_statement"},
    "reconcile.requested": {
        "client_id": "a-client",
        "kind": "bank",
        "period_start": "2026-07-01",
        "period_end": "2026-09-30",
    },
    "return.draft_requested": {
        "client_id": "a-client",
        "jurisdiction": "in",
        "form": "GSTR-3B",
        "period_start": "2026-09-01",
        "period_end": "2026-09-30",
    },
    "calendar.build_requested": {"client_id": "a-client", "as_of": "2026-11-30"},
    "digest.requested": {"as_of": "2026-11-30"},
    "notice.received": {"client_id": "a-client", "document_id": "doc-2"},
    "engagement.prepare_requested": {
        "client_id": "a-client",
        "engagement": "tax_audit_3cd",
        "period_start": "2025-04-01",
        "period_end": "2026-03-31",
    },
    "practice.report_requested": {"report": "wip", "period_start": "2026-11-01", "period_end": "2026-11-30"},
}
