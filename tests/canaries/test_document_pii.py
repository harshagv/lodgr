"""Canaries for uploaded documents: fake PAN, Aadhaar, TFN and bank account numbers inside bank
statements and a Tally export never appear unmasked in log output, the audit log, task summaries,
errors, emitted task payloads or the document listing.

Source: CLAUDE.md "Human-in-the-loop and safety" (PAN, Aadhaar, TFN and bank numbers masked in the
UI and never sent to logs, alerts or model prompts) and "Canary tests". Golden: in-reco-2026q2 and
au-reco-2026q1 (the documents are the golden files with canary values written into narrations of
lines that end up in the mismatch list, so a summary of the mismatches is likely to quote them).

The canary values are the synthetic ones of tests/canaries/test_pii_canaries.py (ZZZ-prefixed PAN;
Aadhaar and TFN with valid check digits so the masker must recognise them). ``result.data`` is not
inspected: whether structured reconciliation data may carry identifiers is a pending human
decision (same scope as test_pii_canaries). The audit log has no export endpoint yet, so it is read
from the test database as a peer reviewer would read an exported log.
"""

from __future__ import annotations

import io
import json
import logging
import sqlite3
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from tests.acceptance_support import Harness, golden
from tests.m2_support import document_bytes, processed_tasks, seed_reco_firm, upload_ok

PAN = "ZZZPK1234Q"
AADHAAR = "2345 6789 0124"
TFN = "876 543 210"
BANK = "001234567890"
RAW_FORMS = [PAN, AADHAAR, AADHAAR.replace(" ", ""), TFN, TFN.replace(" ", ""), BANK]


def leaks(text: str) -> list[str]:
    return [raw for raw in RAW_FORMS if raw in text]


@pytest.fixture
def log_buffer() -> Iterator[io.StringIO]:
    buffer = io.StringIO()
    handler = logging.StreamHandler(buffer)
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    old_level = root.level
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    yield buffer
    root.removeHandler(handler)
    root.setLevel(old_level)


def audit_text(h: Harness) -> str:
    path = h.settings.database_url.removeprefix("sqlite:///")
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
        rows = conn.execute("SELECT actor, action, subject, data FROM audit_events ORDER BY seq").fetchall()
    assert rows, "the audit log should have events for the uploads and tasks"
    return "\n".join(" ".join(str(col) for col in row) for row in rows)


def replace_once(content: bytes, old: str, new: str) -> bytes:
    text = content.decode()
    assert text.count(old) == 1, old
    return text.replace(old, new).encode()


def visible_fields(task: dict[str, Any]) -> dict[str, Any]:
    """What the UI can show of a task, except result.data: every top-level field, the stored
    result's summary/missing, and every emitted task payload."""
    result = task.get("result") or {}
    fields = {k: v for k, v in task.items() if k != "result"}
    fields |= {f"result.{k}": v for k, v in result.items() if k != "data"}
    return fields


def check_no_leaks(h: Harness, tenant_id: str, client_id: str, task_ids: list[str], logs: str) -> None:
    found: dict[str, list[str]] = {}
    for task in processed_tasks(h, tenant_id, task_ids):
        for name, value in visible_fields(task).items():
            raw = leaks(json.dumps(value, ensure_ascii=False))
            if raw:
                found[f"task {task['task_type']} {name}"] = raw
    listing = h.api.get(f"/api/clients/{client_id}/documents", headers=h.headers(tenant_id))
    assert listing.status_code == 200, listing.text[:300]
    if leaks(listing.text):
        found["GET documents"] = leaks(listing.text)
    if leaks(audit_text(h)):
        found["audit log"] = leaks(audit_text(h))
    if leaks(logs):
        found["log output"] = leaks(logs)
    assert found == {}, "unmasked identifiers, by place"


def test_india_documents_with_identifiers_leak_nowhere(
    log_buffer: io.StringIO, harness_factory: Callable[..., Harness]
) -> None:
    """Golden: in-reco-2026q2. A bank-statement narration carries a PAN, an Aadhaar number and a
    bank account number; a Tally narration carries the PAN again. Upload, classify and reconcile
    (bank and ITC); nothing user-visible or logged holds them unmasked."""
    h = harness_factory()
    tenant_id, client_id = seed_reco_firm(h, "in-reco-2026q2")
    sep = replace_once(
        document_bytes("in-reco-2026q2", "bank_2026-09.csv"),
        "NEFT CR-HEMAVATHI STORES",
        f"NEFT CR-HEMAVATHI STORES PAN {PAN} AADHAAR {AADHAAR} A/c No. {BANK}",
    )
    tally = replace_once(
        document_bytes("in-reco-2026q2", "tally_daybook_2026q2.xml"),
        "Paid to Hosur Fasteners by chq 000103",
        f"Paid to Hosur Fasteners by chq 000103, proprietor PAN {PAN}, A/c No. {BANK}",
    )
    files = {
        "bank_2026-07.csv": document_bytes("in-reco-2026q2", "bank_2026-07.csv"),
        "bank_2026-08.csv": document_bytes("in-reco-2026q2", "bank_2026-08.csv"),
        "bank_2026-09.csv": sep,
        "tally_daybook_2026q2.xml": tally,
    }
    for name, content in files.items():
        upload_ok(h, tenant_id, client_id, name, content)
    ids = h.drain()
    for kind, start in (("bank", "2026-07-01"), ("gstr2b_itc", "2026-09-01")):
        payload = {"client_id": client_id, "kind": kind, "period_start": start, "period_end": "2026-09-30"}
        assert h.submit(tenant_id, "reconcile.requested", payload).status_code == 202
    ids += h.drain()
    assert ids, "the uploads should have queued work"
    check_no_leaks(h, tenant_id, client_id, ids, log_buffer.getvalue())


def test_australia_statement_with_tfn_leaks_nowhere(
    log_buffer: io.StringIO,
    harness_factory: Callable[..., Harness],
    start_simulator: Callable[..., str],
) -> None:
    """Golden: au-reco-2026q1. The missing-in-feed line's description carries a TFN and a bank
    account number; after upload, classification and ledger-vs-feed reconciliation nothing
    user-visible or logged holds them unmasked."""
    h = harness_factory(LODGR_SIM_URL=start_simulator(golden("au-reco-2026q1") / "sim"))
    tenant_id, client_id = seed_reco_firm(h, "au-reco-2026q1")
    statement = replace_once(
        document_bytes("au-reco-2026q1", "bank_statement_2026q1.csv"),
        "PAYMENT FROM TUART KITCHENS",
        f"PAYMENT FROM TUART KITCHENS TFN {TFN} ACCOUNT NO {BANK}",
    )
    upload_ok(h, tenant_id, client_id, "bank_statement_2026q1.csv", statement)
    ids = h.drain()
    payload = {
        "client_id": client_id,
        "kind": "ledger_vs_feed",
        "period_start": "2026-07-01",
        "period_end": "2026-09-30",
    }
    assert h.submit(tenant_id, "reconcile.requested", payload).status_code == 202
    ids += h.drain()
    check_no_leaks(h, tenant_id, client_id, ids, log_buffer.getvalue())
